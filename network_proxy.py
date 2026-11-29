"""SOCKS5 configuration shared by the app's HTTP clients and Telethon."""

import os
from urllib.parse import quote


def _enabled() -> bool:
    return os.getenv("SOCKS5_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def configure_outbound_proxy():
    """Set Requests proxy environment and return a Telethon SOCKS5 tuple."""
    if not _enabled():
        return None

    host = os.getenv("SOCKS5_HOST", "").strip()
    raw_port = os.getenv("SOCKS5_PORT", "").strip()
    username = os.getenv("SOCKS5_USERNAME", "")
    password = os.getenv("SOCKS5_PASSWORD", "")
    remote_dns = os.getenv("SOCKS5_REMOTE_DNS", "false").strip().lower() in {
        "1", "true", "yes", "on",
    }

    if not host:
        raise RuntimeError("SOCKS5 включён, но не задан SOCKS5_HOST в .env")
    try:
        port = int(raw_port)
    except ValueError as error:
        raise RuntimeError("SOCKS5 включён: SOCKS5_PORT должен быть числом") from error
    if not 1 <= port <= 65535:
        raise RuntimeError("SOCKS5_PORT должен быть в диапазоне 1–65535")
    if not username or not password:
        raise RuntimeError("SOCKS5 включён: заполните SOCKS5_USERNAME и SOCKS5_PASSWORD в .env")

    try:
        import socks
    except ImportError as error:
        raise RuntimeError("Для SOCKS5 установите зависимости из requirements.txt") from error

    scheme = "socks5h" if remote_dns else "socks5"
    proxy_url = (
        f"{scheme}://{quote(username, safe='')}:{quote(password, safe='')}@{host}:{port}"
    )
    # Requests and other Requests-based clients read these standard variables.
    for name in ("ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "http_proxy", "https_proxy"):
        os.environ[name] = proxy_url
    os.environ["NO_PROXY"] = ""
    os.environ["no_proxy"] = ""

    return (socks.SOCKS5, host, port, remote_dns, username, password)
