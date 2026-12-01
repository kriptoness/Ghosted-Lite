"""Phone-code authorization for the marketer's separate Telegram user account."""
from __future__ import annotations

import os
import re
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

from config import TELEGRAM_PROXY
from telegram_transport import telegram_connection_options


class MarketerTelegramAccount:
    """Owns a separate Telethon session; login secrets are never logged."""

    def __init__(self, session_dir: Path):
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.session_dir.chmod(0o700)
        except OSError:
            pass
        self.session_base = self.session_dir / 'marketer_account'
        self.session_file = self.session_base.with_suffix('.session')
        self.client: TelegramClient | None = None
        self.pending: dict | None = None
        self.account_label = ''

    @staticmethod
    def credentials_configured() -> bool:
        return bool(
            os.getenv('MARKETER_TELEGRAM_API_ID', '').strip()
            and os.getenv('MARKETER_TELEGRAM_API_HASH', '').strip()
        )

    @staticmethod
    def _credentials() -> tuple[int, str]:
        raw_id = os.getenv('MARKETER_TELEGRAM_API_ID', '').strip()
        api_hash = os.getenv('MARKETER_TELEGRAM_API_HASH', '').strip()
        if not raw_id or not api_hash:
            raise ValueError('Сначала заполните API ID и API hash маркетолога в настройках.')
        try:
            api_id = int(raw_id)
        except ValueError as error:
            raise ValueError('API ID должен быть числом. Измените его в настройках.') from error
        if api_id <= 0:
            raise ValueError('API ID должен быть положительным числом.')
        return api_id, api_hash

    @property
    def is_connected(self) -> bool:
        return bool(self.client and self.client.is_connected())

    def _new_client(self) -> TelegramClient:
        api_id, api_hash = self._credentials()
        return TelegramClient(
            str(self.session_base), api_id, api_hash, **telegram_connection_options(TELEGRAM_PROXY)
        )

    async def connect_saved(self) -> bool:
        """Reconnect a previously authorized account after an app restart."""
        if not self.session_file.is_file() or not self.credentials_configured():
            return False
        client = self._new_client()
        await client.connect()
        if not await client.is_user_authorized():
            await client.disconnect()
            return False
        self.client = client
        self.account_label = self._label(await client.get_me())
        self._protect_session_file()
        return True

    async def request_login_code(self, phone: str) -> str:
        phone = re.sub(r'[\s().-]', '', phone)
        if not re.fullmatch(r'\+?\d{7,15}', phone):
            raise ValueError('Введите номер в международном формате, например +79991234567.')
        await self.cancel_pending_login()
        if self.client and self.client.is_connected() and await self.client.is_user_authorized():
            return 'already_connected'

        client = self._new_client()
        try:
            await client.connect()
            if await client.is_user_authorized():
                self.client = client
                self.account_label = self._label(await client.get_me())
                self._protect_session_file()
                return 'already_connected'
            sent = await client.send_code_request(phone)
            self.pending = {
                'client': client,
                'phone': phone,
                'phone_code_hash': sent.phone_code_hash,
                'step': 'code',
                'attempts': 0,
            }
            return 'code_sent'
        except Exception:
            await client.disconnect()
            raise

    async def submit_code(self, code: str) -> str:
        if not self.pending or self.pending.get('step') != 'code':
            raise ValueError('Сначала запросите код входа.')
        code = re.sub(r'\s+', '', code)
        if not re.fullmatch(r'\d{3,10}', code):
            raise ValueError('Код должен содержать только цифры.')
        state = self.pending
        try:
            user = await state['client'].sign_in(
                phone=state['phone'], code=code,
                phone_code_hash=state['phone_code_hash'],
            )
        except SessionPasswordNeededError:
            state['step'] = 'password'
            return 'password_required'
        except Exception:
            state['attempts'] += 1
            if state['attempts'] >= 5:
                await self.cancel_pending_login()
            raise
        await self._finish_login(state['client'], user)
        return 'connected'

    async def submit_password(self, password: str) -> str:
        if not self.pending or self.pending.get('step') != 'password':
            raise ValueError('Сейчас пароль двухэтапной проверки не запрашивается.')
        state = self.pending
        if not password:
            raise ValueError('Пароль не должен быть пустым.')
        try:
            user = await state['client'].sign_in(password=password)
        except Exception:
            state['attempts'] += 1
            if state['attempts'] >= 5:
                await self.cancel_pending_login()
            raise
        await self._finish_login(state['client'], user)
        return 'connected'

    async def _finish_login(self, client: TelegramClient, user) -> None:
        if user is None:
            user = await client.get_me()
        self.account_label = self._label(user)
        self.client = client
        self.pending = None
        session = getattr(client, 'session', None)
        if session is not None and hasattr(session, 'save'):
            session.save()
        self._protect_session_file()

    def _protect_session_file(self) -> None:
        try:
            if self.session_file.exists():
                self.session_file.chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def _label(user) -> str:
        username = getattr(user, 'username', None)
        if username:
            return '@' + username
        first_name = getattr(user, 'first_name', '') or ''
        last_name = getattr(user, 'last_name', '') or ''
        return ' '.join(part for part in (first_name, last_name) if part) or 'аккаунт подключён'

    async def cancel_pending_login(self) -> None:
        state, self.pending = self.pending, None
        if state:
            try:
                await state['client'].disconnect()
            except Exception:
                pass

    async def disconnect(self) -> None:
        await self.cancel_pending_login()
        if self.client:
            try:
                await self.client.disconnect()
            finally:
                self.client = None
