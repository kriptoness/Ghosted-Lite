"""Interactive Telegram user login through a QR code in the terminal."""

import asyncio
import getpass
import sys

import qrcode
from telethon.errors import SessionPasswordNeededError


async def ensure_telegram_login(client) -> None:
    session = getattr(client, 'session', None)
    has_saved_key = session is None or session.auth_key is not None
    await client.connect()
    if has_saved_key and await client.is_user_authorized():
        return

    print("\nОткройте Telegram на телефоне: Настройки → Устройства → Подключить устройство.")
    print("Отсканируйте QR-код ниже. Для отмены нажмите Ctrl+C.\n")

    while True:
        qr_login = await client.qr_login()
        qr = qrcode.QRCode(border=4)
        qr.add_data(qr_login.url)
        qr.make(fit=True)
        qr.print_ascii(tty=sys.stdout.isatty(), invert=True)
        print("Ожидаю подтверждения входа в Telegram...", flush=True)

        try:
            await qr_login.wait()
        except asyncio.TimeoutError:
            print("Срок действия QR-кода истёк. Показываю новый.\n", flush=True)
            continue
        except SessionPasswordNeededError:
            password = await asyncio.to_thread(getpass.getpass, "Пароль двухэтапной проверки Telegram: ")
            await client.sign_in(password=password)

        print("Вход в Telegram выполнен.", flush=True)
        return
