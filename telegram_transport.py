"""Telegram transport for networks that drop a single SOCKS5 CONNECT write."""

import asyncio
import ipaddress
import os
import socket
import struct

from telethon.network.connection.tcpfull import ConnectionTcpFull


async def _read_exact(sock, size):
    loop = asyncio.get_running_loop()
    data = bytearray()
    while len(data) < size:
        part = await loop.sock_recv(sock, size - len(data))
        if not part:
            raise ConnectionError('SOCKS5 closed the connection during negotiation')
        data.extend(part)
    return bytes(data)


class SplitSocks5Connection(ConnectionTcpFull):
    """Keep Telethon's TCP transport and send the SOCKS5 destination separately."""

    async def _proxy_connect(self, timeout=None, local_addr=None):
        _, host, port, _, username, password = self._proxy
        username = username.encode()
        password = password.encode()
        if not (1 <= len(username) <= 255 and 1 <= len(password) <= 255):
            raise ConnectionError('SOCKS5 credentials must each fit in 255 bytes')

        loop = asyncio.get_running_loop()
        sock = await asyncio.wait_for(
            self._open_proxy_socket(host, port, local_addr), timeout=timeout,
        )
        try:
            await asyncio.wait_for(
                self._connect_destination(loop, sock, username, password), timeout=timeout,
            )
        except BaseException:
            sock.close()
            raise
        return sock

    @staticmethod
    async def _open_proxy_socket(host, port, local_addr):
        loop = asyncio.get_running_loop()
        addresses = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        last_error = None
        for family, kind, protocol, _, address in addresses:
            sock = socket.socket(family, kind, protocol)
            try:
                sock.setblocking(False)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if local_addr:
                    sock.bind(local_addr)
                await loop.sock_connect(sock, address)
                return sock
            except OSError as error:
                sock.close()
                last_error = error
            except BaseException:
                sock.close()
                raise
        raise last_error or ConnectionError('SOCKS5 proxy address could not be resolved')

    async def _connect_destination(self, loop, sock, username, password):
        await loop.sock_sendall(sock, b'\x05\x01\x02')
        if await _read_exact(sock, 2) != b'\x05\x02':
            raise ConnectionError('SOCKS5 did not accept password authentication')
        auth = bytes((1, len(username))) + username + bytes((len(password),)) + password
        await loop.sock_sendall(sock, auth)
        if await _read_exact(sock, 2) != b'\x01\x00':
            raise ConnectionError('SOCKS5 rejected the credentials')

        destination = ipaddress.ip_address(self._ip)
        address_type = 1 if destination.version == 4 else 4
        await loop.sock_sendall(sock, bytes((5, 1, 0, address_type)))
        # A separate TCP write for the destination restores CONNECT on the affected route.
        await asyncio.sleep(0.35)
        await loop.sock_sendall(sock, destination.packed + struct.pack('!H', self._port))

        version, status, reserved, bound_type = await _read_exact(sock, 4)
        if version != 5 or reserved or status:
            raise ConnectionError(f'SOCKS5 CONNECT failed (reply 0x{status:02x})')
        if bound_type == 3:
            length = (await _read_exact(sock, 1))[0]
        else:
            length = {1: 4, 4: 16}.get(bound_type)
            if length is None:
                raise ConnectionError('SOCKS5 returned an unknown address type')
        await _read_exact(sock, length + 2)


def telegram_connection_options(proxy):
    options = {'proxy': proxy}
    split_connect = os.getenv('SOCKS5_SPLIT_CONNECT', '').strip().lower()
    if proxy and split_connect in {'1', 'true', 'yes', 'on'}:
        options['connection'] = SplitSocks5Connection
    return options
