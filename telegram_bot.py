"""Telegram Bot API menus, messages, media, and update polling."""
from __future__ import annotations

import asyncio
import html
import io
import json
from pathlib import Path
import re
from threading import local
from typing import Optional, Tuple, Union
from urllib.parse import quote

import requests

from config import BOT_API_BASE_URL, MAIN_MENU_IMAGE, logger
from stores import ChannelStore, PromptStore, SocialDefaultsStore
from utils import markdown_to_telegram_html, redact_secret


# Telegram's cloud Bot API may reject a multipart request well before the
# per-file limit is reached. Leave room below 50 MiB for multipart metadata.
MAX_MEDIA_GROUP_BYTES = 45 * 1024 * 1024
# ``requests`` uses its connect timeout while writing a multipart body too.
# Large video albums therefore need the extended value in both positions.
MEDIA_UPLOAD_TIMEOUT = (600, 600)
MAX_PROMPT_DOCUMENT_BYTES = 64 * 1024
PROMPT_PREVIEW_CHARS = 1200
UPDATE_WAIT_SECONDS = 8


class TelegramBotPublisher:
    """Sends content to user via Telegram Bot API"""
    
    def __init__(self, bot_token: str, user_id: int = None):
        self.bot_token = bot_token
        self.user_id = user_id
        self.base_url = f"{BOT_API_BASE_URL}/bot{bot_token}"
        self.blocked_recipient_ids: set[int] = set()
        self._update_session = requests.Session()
        self._interactive_requests = local()
        logger.info(f"Bot publisher initialized")

    def _post_interactive(self, url, **kwargs):
        # A Session isn't shared between the executor's worker threads.
        session = getattr(self._interactive_requests, 'session', None)
        if session is None:
            session = requests.Session()
            self._interactive_requests.session = session
        kwargs.setdefault('timeout', (8, 15))
        return session.post(url, **kwargs)

    def record_delivery_failure(self, chat_id: int, response_text: str) -> None:
        """Remember recipients that Telegram says can no longer receive the bot."""
        if 'blocked by the user' in response_text.lower() or 'user_is_blocked' in response_text.lower():
            self.blocked_recipient_ids.add(chat_id)

    def is_recipient_blocked(self, chat_id: int) -> bool:
        return chat_id in self.blocked_recipient_ids

    async def configure_main_menu(self) -> None:
        """Put the single Main Menu command into Telegram's menu-button area."""
        try:
            response = await asyncio.to_thread(
                self._post_interactive,
                f"{self.base_url}/setMyCommands",
                data={
                    'commands': json.dumps([
                        {'command': 'start', 'description': '👤 Главное меню'},
                        {'command': 'groq', 'description': '🤖 Спросить Groq'},
                        {'command': 'marketer', 'description': '📣 AI-маркетолог'},
                    ]),
                },
                timeout=15,
            )
            response.raise_for_status()

            response = await asyncio.to_thread(
                self._post_interactive,
                f"{self.base_url}/setChatMenuButton",
                data={
                    'menu_button': json.dumps({'type': 'commands'}),
                },
                timeout=15,
            )
            response.raise_for_status()
        except Exception as error:
            logger.warning("Could not configure bot menu: %s", redact_secret(error))

    async def send_main_menu(self, chat_id: int, is_subscribed: bool = False, is_enabled: bool = False) -> bool:
        """Show the content opened by the /start menu command."""
        menu_text = '☰ <b>Главное меню</b>\n\nВыберите нужный раздел.'
        if is_subscribed:
            status = 'включена ✅' if is_enabled else 'выключена ⛔'
            menu_text += f'\nРассылка: <b>{status}</b>'
            keyboard = [
                [
                    {'text': '📺 Каналы', 'callback_data': 'channels'},
                    {'text': '📊 Статистика', 'callback_data': 'statistics'},
                ],
                [
                    {'text': '🌐 Площадки', 'callback_data': 'social_defaults'},
                    {'text': '👤 Профили', 'callback_data': 'profiles'},
                ],
                [
                    {'text': '🧠 Промпты', 'callback_data': 'prompts'},
                    {'text': '🤖 AI-агенты', 'callback_data': 'ai_agents'},
                ],
                [
                    {'text': '⚙️ Настройки', 'callback_data': 'environment'},
                    {'text': '🪪 Мой ID', 'callback_data': 'my_id'},
                ],
                [
                    {'text': '✅ Вкл рассылку', 'callback_data': 'mailing_on'},
                    {'text': '⛔ Выкл рассылку', 'callback_data': 'mailing_off'},
                ],
            ]
            if self.user_id and chat_id == self.user_id:
                keyboard.insert(3, [{'text': '🖥 Мониторинг системы', 'callback_data': 'system_monitor'}])
        else:
            menu_text += 'Чтобы получать посты, откройте «Подключить посты» и введите пароль.'
            keyboard = [
                [
                    {'text': '🪪 Мой ID', 'callback_data': 'my_id'},
                    {'text': '🔐 Подключить', 'callback_data': 'connect_access'},
                ],
            ]
        reply_markup = json.dumps({
            'inline_keyboard': keyboard,
        })
        data = {
            'chat_id': chat_id,
            'text': menu_text,
            'parse_mode': 'HTML',
            'reply_markup': reply_markup,
        }
        try:
            if MAIN_MENU_IMAGE.is_file():
                with MAIN_MENU_IMAGE.open('rb') as image_file:
                    response = await asyncio.to_thread(
                        self._post_interactive,
                        f"{self.base_url}/sendPhoto",
                        data={
                            'chat_id': chat_id,
                            'caption': menu_text,
                            'parse_mode': 'HTML',
                            'reply_markup': reply_markup,
                        },
                        files={'photo': image_file},
                    )
            else:
                logger.warning("Main-menu image not found: %s", MAIN_MENU_IMAGE)
                response = await asyncio.to_thread(self._post_interactive, f"{self.base_url}/sendMessage", data=data)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error("Could not send main menu: %s", redact_secret(error))
            return False

    async def send_ai_agents_menu(self, chat_id: int) -> bool:
        text = (
            '🤖 <b>AI-агенты</b>\n\n'
            'Редакционный агент выбирает посты автоматически. AI-маркетолог управляет целями '
            'и сообщает о ходе работы. Аккаунт маркетолога подключается отдельно.'
        )
        keyboard = [
            [{'text': '📣 AI-маркетолог · статус', 'callback_data': 'marketer_status'}],
            [{'text': '👤 Аккаунт маркетолога', 'callback_data': 'marketer_account'}],
            [{'text': '⬅️ Главное меню', 'callback_data': 'main_menu'}],
        ]
        try:
            response = await asyncio.to_thread(self._post_interactive, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                'reply_markup': json.dumps({'inline_keyboard': keyboard}),
            }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send AI agents menu: %s', redact_secret(error))
            return False

    async def send_marketer_account_menu(
        self, chat_id: int, api_id_configured: bool, api_hash_configured: bool,
        account_label: str = '', login_pending: str = '',
    ) -> bool:
        api_id_status = 'задан ✅' if api_id_configured else 'не задан'
        api_hash_status = 'задан ✅' if api_hash_configured else 'не задан'
        account_status = account_label or 'не подключён'
        pending = f'\nТекущий шаг входа: {html.escape(login_pending)}.' if login_pending else ''
        text = (
            '👤 <b>Аккаунт AI-маркетолога</b>\n\n'
            f'API ID: {api_id_status}\nAPI hash: {api_hash_status}\n'
            f'Аккаунт: {html.escape(account_status)}{pending}\n\n'
            'Сначала задайте API ID и API hash, перезапустите Ghosted, затем подключите аккаунт. '
            'Код и пароль 2FA удаляются из чата после обработки; значения не показываются в меню.'
        )
        keyboard = [
            [{'text': '🔢 Задать API ID', 'callback_data': 'env:edit:MARKETER_TELEGRAM_API_ID'}],
            [{'text': '🔐 Задать API hash', 'callback_data': 'env:edit:MARKETER_TELEGRAM_API_HASH'}],
            [{'text': '📲 Подключить аккаунт', 'callback_data': 'marketer-account:connect'}],
            [{'text': '⬅️ К AI-агентам', 'callback_data': 'ai_agents'}],
        ]
        try:
            response = await asyncio.to_thread(self._post_interactive, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                'reply_markup': json.dumps({'inline_keyboard': keyboard}),
            }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send marketer account menu: %s', redact_secret(error))
            return False

    async def send_environment_menu(self, chat_id: int, environment, page: int = 0) -> bool:
        """Show editable variables from this project's .env file."""
        keys = environment.keys()
        page_size = 16
        pages = max(1, (len(keys) + page_size - 1) // page_size)
        page = max(0, min(page, pages - 1))
        visible_keys = keys[page * page_size:(page + 1) * page_size]
        keyboard = [
            [{'text': '🌍 Сайт предпросмотра', 'callback_data': 'website_settings'}],
            *[[{'text': key, 'callback_data': f'env:edit:{key}'}] for key in visible_keys],
            [{'text': '🤖 Аккаунт AI-маркетолога', 'callback_data': 'marketer_account'}],
        ]
        if pages > 1:
            navigation = []
            if page > 0:
                navigation.append({'text': '◀️', 'callback_data': f'env:page:{page - 1}'})
            navigation.append({'text': f'{page + 1}/{pages}', 'callback_data': 'environment'})
            if page < pages - 1:
                navigation.append({'text': '▶️', 'callback_data': f'env:page:{page + 1}'})
            keyboard.append(navigation)
        text = (
            '⚙️ <b>Настройки .env</b>\n\n'
            'Выберите переменную для изменения. Секретные текущие значения не показываются. '
            'После сохранения перезапустите Lite, чтобы настройки, загруженные при старте, применились.'
        )
        try:
            response = await asyncio.to_thread(
                self._post_interactive, f'{self.base_url}/sendMessage', data={
                    'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                    'reply_markup': json.dumps({'inline_keyboard': keyboard}),
                }, timeout=15,
            )
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send environment menu: %s', redact_secret(error))
            return False

    async def send_website_settings_menu(self, chat_id: int, environment) -> bool:
        """Show the public preview URL and local preview listener settings."""
        public_url = environment.values.get('PREVIEW_BASE_URL', '').strip()
        host = environment.values.get('PREVIEW_HOST', '127.0.0.1').strip()
        port = environment.values.get('PREVIEW_PORT', '8000').strip()
        url_status = 'указан ✅' if public_url else 'не указан'
        text = (
            '🌍 <b>Сайт предпросмотра</b>\n\n'
            f'Публичный URL: <b>{url_status}</b>\n'
            f'Адрес прослушивания: <code>{html.escape(host or "—")}</code>\n'
            f'Порт: <code>{html.escape(port or "—")}</code>\n\n'
            'Укажите HTTPS-адрес домена или туннеля. Сам бот не создаёт домен и туннель. '
            'HTTPS-сертификат сюда загружать не нужно: его предоставляет туннель или веб-прокси. '
            'После изменения этих параметров перезапустите Lite.\n\n'
            'Заполненный URL ещё не подтверждает доступность сайта из интернета.'
        )
        keyboard = [
            [{'text': '🔗 Публичный HTTPS URL', 'callback_data': 'site:edit:PREVIEW_BASE_URL'}],
            [{'text': '🖥 Адрес прослушивания', 'callback_data': 'site:edit:PREVIEW_HOST'}],
            [{'text': '🔌 Порт', 'callback_data': 'site:edit:PREVIEW_PORT'}],
            [{'text': '⬅️ Настройки', 'callback_data': 'environment'}],
        ]
        try:
            response = await asyncio.to_thread(self._post_interactive, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                'reply_markup': json.dumps({'inline_keyboard': keyboard}),
            }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send website settings menu: %s', redact_secret(error))
            return False

    async def send_system_monitor_report(
        self, chat_id: int, text: str, message_id: Optional[int] = None,
    ) -> bool:
        """Send or refresh the on-demand Android system report in place."""
        keyboard = [
            [{'text': '🔄 Обновить', 'callback_data': 'system_monitor:refresh'}],
            [{'text': '⬅️ Главное меню', 'callback_data': 'main_menu'}],
        ]
        endpoint = 'editMessageText' if message_id else 'sendMessage'
        data = {
            'chat_id': chat_id,
            'text': text,
            'parse_mode': 'HTML',
            'reply_markup': json.dumps({'inline_keyboard': keyboard}),
        }
        if message_id:
            data['message_id'] = message_id
        try:
            response = await asyncio.to_thread(
                self._post_interactive, f'{self.base_url}/{endpoint}', data=data, timeout=20,
            )
            response.raise_for_status()
            result = response.json()
            if not result.get('ok'):
                description = result.get('description', 'Telegram API error')
                if message_id and 'message is not modified' in description.lower():
                    return True
                raise RuntimeError(description)
            return True
        except Exception as error:
            logger.error('Could not send system monitor report: %s', redact_secret(error))
            return False

    async def send_social_defaults_menu(self, chat_id: int, defaults: SocialDefaultsStore) -> bool:
        """Show switches that control default platform AI work and selection."""
        titles = {
            'telegram': 'Telegram · рерайт',
            'instagram': 'Instagram · адаптация',
            'threads': 'Threads · адаптация',
            'tiktok': 'TikTok · сценарий карусели',
            'reels': 'Reels · сценарий карусели',
        }
        keyboard = [[{
            'text': f"{'✅' if defaults.is_enabled(platform) else '⛔'} {titles[platform]}",
            'callback_data': f'social-default:set:{platform}:{0 if defaults.is_enabled(platform) else 1}',
        }] for platform in SocialDefaultsStore.PLATFORMS]
        text = (
            '🌐 <b>Площадки по умолчанию</b>\n\n'
            'Telegram, Instagram и Threads: выключение пропускает их отдельный ИИ-запрос для новых '
            'постов и снимает выбор площадки по умолчанию. TikTok и Reels: выключение не отправляет '
            'запрос при открытии вкладки. Сохранённые версии текста не пересоздаются.\n\n'
            'Фильтрация общая. Сценарии TikTok и Reels создаются только при включённой площадке и открытии вкладки.'
        )
        try:
            response = await asyncio.to_thread(self._post_interactive, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                'reply_markup': json.dumps({'inline_keyboard': keyboard}),
            }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send social defaults menu: %s', redact_secret(error))
            return False

    async def send_preview_profiles_menu(self, chat_id: int, profiles: dict) -> bool:
        lines = ['👤 <b>Профили предпросмотра</b>',
                 'Личные настройки отображения, не подключение аккаунтов. Аватар пока нейтральный.']
        keyboard = []
        for platform, title in (('instagram', 'Instagram'), ('threads', 'Threads')):
            profile = profiles.get(platform, {})
            username = '@' + profile['username'] if profile.get('username') else 'не задано'
            name = profile.get('display_name') or 'не задано'
            lines.append(f'<b>{title}</b>\n@имя: {html.escape(username)}\nИмя: {html.escape(name)}')
            keyboard.append([
                {'text': f'{title}: @имя', 'callback_data': f'profile:{platform}:username'},
                {'text': f'{title}: имя', 'callback_data': f'profile:{platform}:display_name'},
            ])
        try:
            response = await asyncio.to_thread(self._post_interactive, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': '\n\n'.join(lines), 'parse_mode': 'HTML',
                'reply_markup': json.dumps({'inline_keyboard': keyboard}),
            }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not show preview profile settings: %s', type(error).__name__)
            return False
    
    async def send_channels_menu(self, chat_id: int, category: Optional[str] = None, channels: Optional[list[str]] = None) -> bool:
        """Show channel categories or controls for one selected category."""
        if category is None:
            text = '📺 <b>Каналы</b>\n\nВыберите, как обрабатывать публикации:'
            keyboard = [
                [{'text': '🔎 Фильтрация', 'callback_data': 'channels:filtered'}],
                [{'text': '📨 Без фильтрации', 'callback_data': 'channels:unfiltered'}],
                [{'text': '📤 Канал публикации', 'callback_data': 'publish_channel'}],
            ]
        else:
            title = '🔎 С фильтрацией' if category == ChannelStore.FILTERED else '📨 Без фильтрации'
            listed_channels = '\n'.join(channels or []) or 'Пока нет каналов.'
            text = f'📺 <b>{title}</b>\n\n{listed_channels}\n\nОтправьте username в формате @channel.'
            keyboard = [
                [{'text': '➕ Добавить', 'callback_data': f'channel:add:{category}'}],
                [{'text': '➖ Убрать', 'callback_data': f'channel:remove:{category}'}],
                [{'text': '◀️ Категории', 'callback_data': 'channels'}],
            ]
        try:
            response = await asyncio.to_thread(
                self._post_interactive,
                f'{self.base_url}/sendMessage',
                data={
                    'chat_id': chat_id,
                    'text': text,
                    'parse_mode': 'HTML',
                    'reply_markup': json.dumps({'inline_keyboard': keyboard}),
                },
                timeout=15,
            )
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send channels menu: %s', redact_secret(error))
            return False

    async def send_publish_channel_menu(self, chat_id: int, channel: str) -> bool:
        """Show and edit the channel that receives approved posts."""
        try:
            response = await asyncio.to_thread(
                self._post_interactive, f'{self.base_url}/sendMessage', data={
                    'chat_id': chat_id,
                    'text': f'📤 <b>Канал публикации</b>\n\nСейчас: {html.escape(channel)}',
                    'parse_mode': 'HTML',
                    'reply_markup': json.dumps({'inline_keyboard': [[
                        {'text': '✏️ Изменить', 'callback_data': 'channel:publish'},
                        {'text': '◀️ Каналы', 'callback_data': 'channels'},
                    ]]}),
                }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send publish channel menu: %s', redact_secret(error))
            return False

    async def send_statistics_menu(
        self, chat_id: int, stats: dict[str, int],
        channel_stats: Optional[dict[str, dict[str, int]]] = None,
        page: int = 0,
    ) -> Union[bool, int]:
        """Show lifetime totals and the per-source breakdown."""
        channel_stats = channel_stats or {}
        channel_items = list(channel_stats.items())
        page_size = 30
        page_count = max(1, (len(channel_items) + page_size - 1) // page_size)
        page = max(0, min(int(page), page_count - 1))
        lines = [
            '📊 <b>Статистика — за всё время</b>',
            '',
            f'✅ Опубликовано: <b>{stats["published"]}</b>',
            f'🗑 Отклонено вручную: <b>{stats["rejected"]}</b>',
            f'🚫 Отфильтровано автоматически: <b>{stats.get("filtered", 0)}</b>',
            f'✏️ Изменено: <b>{stats["edited"]}</b>',
            f'🔎 Проверок информации: <b>{stats["checked"]}</b>',
            '',
            '<b>По каналам мониторинга</b>',
        ]
        if channel_items:
            for channel, counts in channel_items[page * page_size:(page + 1) * page_size]:
                lines.append(
                    f'<code>{html.escape(channel)}</code> — '
                    f'✅ {counts.get("published", 0)} · '
                    f'🗑 {counts.get("rejected", 0)} · '
                    f'🚫 {counts.get("filtered", 0)} · '
                    f'✏️ {counts.get("edited", 0)} · '
                    f'🔎 {counts.get("checked", 0)}'
                )
        else:
            lines.append('Каналы мониторинга пока не добавлены.')
        lines.extend([
            '',
            '<i>Общие итоги сохраняют прежнюю историю. Разбивка по каналам '
            'накапливается с момента включения нового учёта.</i>',
        ])
        text = '\n'.join(lines)
        keyboard = []
        if page_count > 1:
            navigation = []
            if page > 0:
                navigation.append({'text': '◀️ Назад', 'callback_data': f'statistics:page:{page - 1}'})
            navigation.append({'text': f'{page + 1}/{page_count}', 'callback_data': 'statistics'})
            if page + 1 < page_count:
                navigation.append({'text': 'Дальше ▶️', 'callback_data': f'statistics:page:{page + 1}'})
            keyboard.append(navigation)
        keyboard.append([{'text': '♻️ Сбросить статистику', 'callback_data': 'statistics:reset'}])
        try:
            response = await asyncio.to_thread(self._post_interactive, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML',
                'reply_markup': json.dumps({'inline_keyboard': keyboard}),
            }, timeout=15)
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send statistics menu: %s', redact_secret(error))
            return False

    async def send_prompts_menu(self, chat_id: int, category: Optional[str] = None, prompt: Optional[str] = None) -> bool:
        """Show editable prompt categories or the current prompt for one category."""
        if category is None:
            text = '🧠 <b>Настройка промптов</b>\n\nВыберите промпт для просмотра или изменения.'
            keyboard = [
                [{'text': '🔎 Фильтрация', 'callback_data': 'prompt:filter'}],
                [{'text': '✍️ Рерайт', 'callback_data': 'prompt:rewrite'}],
                [{'text': '📸 Instagram', 'callback_data': 'prompt:instagram'}],
                [{'text': '🧵 Threads', 'callback_data': 'prompt:threads'}],
                [{'text': '🗂 TikTok — сценарий визуалов', 'callback_data': f'prompt:{PromptStore.TIKTOK_VISUAL}'}],
                [{'text': '🎨 TikTok — промпт изображения', 'callback_data': f'prompt:{PromptStore.TIKTOK_IMAGE}'}],
                [{'text': '🗂 Reels — сценарий визуалов', 'callback_data': f'prompt:{PromptStore.REELS_VISUAL}'}],
                [{'text': '🎨 Reels — промпт изображения', 'callback_data': f'prompt:{PromptStore.REELS_IMAGE}'}],
            ]
        else:
            title = {
                PromptStore.FILTER: '🔎 Фильтрация',
                PromptStore.REWRITE: '✍️ Рерайт',
                PromptStore.INSTAGRAM: '📸 Instagram',
                PromptStore.THREADS: '🧵 Threads',
                PromptStore.TIKTOK_VISUAL: '🗂 TikTok — сценарий визуалов',
                PromptStore.TIKTOK_IMAGE: '🎨 TikTok — промпт изображения',
                PromptStore.REELS_VISUAL: '🗂 Reels — сценарий визуалов',
                PromptStore.REELS_IMAGE: '🎨 Reels — промпт изображения',
            }.get(category, '🧠 Промпт')
            prompt = prompt or ''
            prompt_preview = prompt[:PROMPT_PREVIEW_CHARS]
            if len(prompt) > PROMPT_PREVIEW_CHARS:
                prompt_preview += '\n… (показана часть)'
            prompt_length = f'{len(prompt):,}'.replace(',', ' ')
            text = (
                f'🧠 <b>{title}</b>\n\n'
                f'Полный промпт: <b>{prompt_length}</b> символов.\n'
                'Чтобы заменить его, отправьте UTF-8 .txt-файл или короткий текст.\n\n'
                f'<pre>{html.escape(prompt_preview)}</pre>'
            )
            keyboard = [
                [{'text': '✏️ Изменить промпт', 'callback_data': f'prompt:edit:{category}'}],
                [{'text': '📥 Скачать полный .txt', 'callback_data': f'prompt:download:{category}'}],
                [{'text': '◀️ Все промпты', 'callback_data': 'prompts'}],
            ]
        try:
            response = await asyncio.to_thread(
                self._post_interactive,
                f'{self.base_url}/sendMessage',
                data={
                    'chat_id': chat_id,
                    'text': text,
                    'parse_mode': 'HTML',
                    'reply_markup': json.dumps({'inline_keyboard': keyboard}),
                },
                timeout=15,
            )
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send prompts menu: %s', redact_secret(error))
            return False

    async def send_prompt_document(self, chat_id: int, category: str, prompt: str) -> bool:
        """Send a complete editable prompt as a UTF-8 text file."""
        filename = f'{category}.txt'
        try:
            response = await asyncio.to_thread(
                requests.post,
                f'{self.base_url}/sendDocument',
                data={
                    'chat_id': chat_id,
                    'caption': f'Полный текст промпта «{category}». Отредактируйте файл и отправьте его боту.',
                },
                files={'document': (filename, io.BytesIO(prompt.encode('utf-8')), 'text/plain')},
                timeout=(10, 30),
            )
            response.raise_for_status()
            return True
        except Exception as error:
            logger.error('Could not send prompt document (%s)', type(error).__name__)
            return False

    async def download_text_document(self, document: dict) -> str:
        """Download and decode a small UTF-8 .txt document sent to the bot."""
        if not isinstance(document, dict):
            raise ValueError('Пришлите промпт файлом с расширением .txt.')
        filename = str(document.get('file_name') or '')
        if not filename.lower().endswith('.txt'):
            raise ValueError('Поддерживаются только файлы с расширением .txt.')
        file_id = document.get('file_id')
        if not isinstance(file_id, str) or not file_id:
            raise ValueError('Telegram не передал идентификатор файла. Отправьте .txt ещё раз.')
        file_size = document.get('file_size')
        if isinstance(file_size, int) and file_size > MAX_PROMPT_DOCUMENT_BYTES:
            raise ValueError('Файл слишком большой. Максимальный размер — 64 КБ.')
        try:
            content = await asyncio.to_thread(self._download_document_bytes, file_id)
            if len(content) > MAX_PROMPT_DOCUMENT_BYTES:
                raise ValueError('Файл слишком большой. Максимальный размер — 64 КБ.')
            text = content.decode('utf-8-sig')
        except UnicodeDecodeError as error:
            raise ValueError('Не удалось прочитать файл. Сохраните его в кодировке UTF-8.') from error
        except requests.RequestException as error:
            raise ValueError('Не удалось скачать файл из Telegram. Отправьте .txt ещё раз.') from error
        if '\x00' in text:
            raise ValueError('Файл должен содержать обычный текст в кодировке UTF-8.')
        return text

    async def download_voice(self, voice: dict) -> bytes:
        """Read a Telegram voice note for remote transcription, with a size cap."""
        if not isinstance(voice, dict) or not voice.get('file_id'):
            raise ValueError('Telegram не передал голосовое сообщение.')
        if voice.get('file_size', 0) > 25 * 1024 * 1024:
            raise ValueError('Голосовое сообщение больше 25 МБ.')

        def read() -> bytes:
            response = requests.get(f'{self.base_url}/getFile',
                                    params={'file_id': voice['file_id']}, timeout=(5, 15))
            response.raise_for_status()
            path = response.json()['result']['file_path']
            url = f'{BOT_API_BASE_URL}/file/bot{self.bot_token}/{quote(path, safe="/")}'
            with requests.get(url, stream=True, timeout=(5, 60)) as downloaded:
                downloaded.raise_for_status()
                chunks = []
                size = 0
                for chunk in downloaded.iter_content(8192):
                    size += len(chunk)
                    if size > 25 * 1024 * 1024:
                        raise ValueError('Голосовое сообщение больше 25 МБ.')
                    chunks.append(chunk)
                data = b''.join(chunks)
            if len(data) > 25 * 1024 * 1024:
                raise ValueError('Голосовое сообщение больше 25 МБ.')
            return data

        return await asyncio.to_thread(read)

    def _download_document_bytes(self, file_id: str) -> bytes:
        """Fetch a bounded document body through the configured Telegram Bot API."""
        file_info_response = requests.get(
            f'{self.base_url}/getFile', params={'file_id': file_id}, timeout=(5, 15),
        )
        file_info_response.raise_for_status()
        try:
            file_info = file_info_response.json()
        except ValueError as error:
            raise ValueError('Telegram вернул некорректный ответ о файле. Отправьте .txt ещё раз.') from error
        result = file_info.get('result') if isinstance(file_info, dict) and file_info.get('ok') else None
        file_path = result.get('file_path') if isinstance(result, dict) else None
        if not isinstance(file_path, str) or not file_path:
            raise ValueError('Telegram не вернул путь к файлу. Отправьте .txt ещё раз.')

        file_url = f'{BOT_API_BASE_URL}/file/bot{self.bot_token}/{quote(file_path, safe="/")}'
        file_response = requests.get(file_url, stream=True, timeout=(5, 20))
        try:
            file_response.raise_for_status()
            content_length = file_response.headers.get('Content-Length')
            if content_length:
                try:
                    content_length = int(content_length)
                except (TypeError, ValueError) as error:
                    raise ValueError('Telegram вернул некорректный размер файла.') from error
                if content_length > MAX_PROMPT_DOCUMENT_BYTES:
                    raise ValueError('Файл слишком большой. Максимальный размер — 64 КБ.')
            content = bytearray()
            for chunk in file_response.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                content.extend(chunk)
                if len(content) > MAX_PROMPT_DOCUMENT_BYTES:
                    raise ValueError('Файл слишком большой. Максимальный размер — 64 КБ.')
            return bytes(content)
        finally:
            file_response.close()

    async def get_user_id(self) -> int:
        """Get user ID by sending a test message"""
        url = f"{self.base_url}/getUpdates"
        
        try:
            response = await asyncio.to_thread(requests.get, url)
            data = response.json()
            
            if data.get('ok') and data.get('result'):
                # Get the most recent message
                for update in reversed(data['result']):
                    if 'message' in update:
                        user_id = update['message']['from']['id']
                        print(f"✅ Ваш User ID: {user_id}")
                        logger.info(f"User ID detected: {user_id}")
                        return user_id
            
            print("⚠️  Не удалось автоматически определить User ID")
            print("📝 Отправьте любое сообщение вашему боту и перезапустите скрипт")
            return None
        
        except Exception as e:
            logger.error("Error getting user ID: %s", redact_secret(e))
            return None
    
    async def send_message(self, text: str, media_paths: list = None, chat_id: Optional[int] = None) -> bool:
        """
        Send message with optional media to user
        Returns True if successful
        """
        recipient_id = chat_id or self.user_id
        if not recipient_id:
            print("❌ User ID не установлен. Отправьте сообщение боту и перезапустите.")
            return False
        
        try:
            if media_paths and len(media_paths) > 0:
                # Send message with media
                return await self._send_with_media(text, media_paths, recipient_id)
            else:
                # Send text-only message
                return await self._send_text(text, recipient_id)
        
        except Exception as e:
            logger.error("Error sending message: %s", redact_secret(e))
            return False

    async def send_post_message(
        self, text: str, media_paths: list = None, chat_id: Optional[int] = None,
        media_metadata: Optional[list[dict]] = None,
    ) -> Tuple[bool, Optional[dict], list[int]]:
        """Send a new post and return a reusable Telegram media reference when present."""
        if media_paths and len(media_paths) > 0:
            success, reference = await self._send_with_media_result(
                text, media_paths, chat_id or self.user_id, media_metadata,
            )
            return success, reference, (reference or {}).get('message_ids', [])
        return await self._send_text_post(text, chat_id or self.user_id)

    async def _send_text_post(self, text: str, chat_id: int) -> Tuple[bool, Optional[dict], list[int]]:
        message_ids = []
        for chunk in [text[index:index + 3500] for index in range(0, len(text), 3500)] or ['']:
            response = await asyncio.to_thread(requests.post, f'{self.base_url}/sendMessage', data={
                'chat_id': chat_id, 'text': markdown_to_telegram_html(chunk), 'parse_mode': 'HTML',
                'link_preview_options': '{"is_disabled": true}',
            })
            if response.status_code != 200:
                logger.error('Failed to send text: %s', redact_secret(response.text))
                self.record_delivery_failure(chat_id, response.text)
                return False, None, message_ids
            message_ids.append(response.json()['result']['message_id'])
        return True, None, message_ids
    
    async def _send_text(self, text: str, chat_id: int) -> bool:
        """Send text-only message"""
        url = f"{self.base_url}/sendMessage"
        # Telegram rejects messages longer than 4096 characters.
        chunks = [text[index:index + 3500] for index in range(0, len(text), 3500)] or ['']
        for chunk in chunks:
            data = {
                'chat_id': chat_id,
                'text': markdown_to_telegram_html(chunk),
                'parse_mode': 'HTML',
                'link_preview_options': '{"is_disabled": true}',
            }
            response = await asyncio.to_thread(self._post_interactive, url, data=data)
            if response.status_code != 200:
                logger.error("Failed to send text: %s", redact_secret(response.text))
                self.record_delivery_failure(chat_id, response.text)
                print(f"🔴 ОШИБКА API: {redact_secret(response.text)}")
                return False

        logger.info("Text message sent successfully")
        return True

    async def send_post_actions(
        self, source_link: str, edit_token: str, chat_id: int,
        preview_url: Optional[str] = None,
    ) -> bool | int:
        """Send source and editing controls for a prepared post."""
        url = f"{self.base_url}/sendMessage"
        data = {
            'chat_id': chat_id,
            'text': 'Действие',
            'reply_markup': json.dumps({
                'inline_keyboard': ([
                    [{'text': '👀 Предпросмотр', 'url': preview_url}]
                ] if preview_url else []) + [[
                    {
                        'text': '📎 Источник',
                        'url': source_link,
                    },
                    {
                        'text': '✏️ Изменить',
                        'callback_data': f'edit:{edit_token}',
                    },
                    {
                        'text': '⚠️ Недостоверная информация',
                        'callback_data': f'unverified:{edit_token}',
                    },
                ], [
                    {
                        'text': '🔎 Проверить информацию',
                        'callback_data': f'verify:{edit_token}',
                    },
                ], [
                    {'text': '🗑 Отклонить', 'callback_data': f'reject:{edit_token}'},
                    {'text': '✅ Опубликовать', 'callback_data': f'publish:{edit_token}'},
                ]],
            }),
        }

        try:
            response = await asyncio.to_thread(requests.post, url, data=data)
            if response.status_code == 200:
                logger.info("Post action buttons sent successfully")
                try:
                    return int(response.json()['result']['message_id'])
                except (ValueError, KeyError, TypeError, AttributeError):
                    return True

            logger.error("Failed to send post action buttons: %s", redact_secret(response.text))
            print(f"🔴 ОШИБКА API: {redact_secret(response.text)}")
            return False
        except Exception as e:
            logger.error("Error sending post action buttons: %s", redact_secret(e))
            return False

    async def get_updates(self, offset: Optional[int]) -> list[dict]:
        """Receive new user messages and inline-button clicks from Telegram."""
        params = {
            # Telegram returns immediately when an update arrives.
            'timeout': UPDATE_WAIT_SECONDS,
            'allowed_updates': json.dumps(['callback_query', 'message']),
        }
        if offset is not None:
            params['offset'] = offset

        response = await asyncio.to_thread(
            self._update_session.get,
            f"{self.base_url}/getUpdates",
            params=params,
            timeout=(6, UPDATE_WAIT_SECONDS + 7),
        )
        response.raise_for_status()
        data = response.json()
        if not data.get('ok'):
            raise RuntimeError(f"Telegram getUpdates error: {data}")
        return data.get('result', [])

    async def answer_callback_query(self, callback_id: str) -> None:
        """Stop the loading animation after an inline button is pressed."""
        try:
            await asyncio.to_thread(
                self._post_interactive,
                f"{self.base_url}/answerCallbackQuery",
                data={'callback_query_id': callback_id},
                timeout=(3, 5),
            )
        except Exception as error:
            logger.warning('Could not answer callback query: %s', redact_secret(error))
    
    async def _send_with_media(self, text: str, media_paths: list, chat_id: int) -> bool:
        """Send message with photo or video."""
        success, _ = await self._send_with_media_result(text, media_paths, chat_id)
        return success

    async def _send_with_media_result(
        self, text: str, media_paths: list, chat_id: int, media_metadata: Optional[list[dict]] = None,
    ) -> Tuple[bool, Optional[dict]]:
        """Send visual media as one native Telegram post or album."""
        if not media_paths:
            return await self._send_text(text, chat_id), None

        caption = markdown_to_telegram_html(text)
        message_ids: list[int] = []
        if len(caption) > 1024:
            sent, _, text_message_ids = await self._send_text_post(text, chat_id)
            if not sent:
                return False, None
            message_ids.extend(text_message_ids)
            caption = ''

        media_types = [self._visual_media_type(path) for path in media_paths]
        metadata_by_path = {
            str(path): metadata for path, metadata in zip(media_paths, media_metadata or [])
        }
        if any(media_type is None for media_type in media_types):
            unsupported = next(path.name for path, media_type in zip(media_paths, media_types) if media_type is None)
            logger.error('Unsupported non-visual attachment for one Telegram media post: %s', unsupported)
            return False, None

        try:
            results = []
            # Telegram albums are limited to 10 items and the whole multipart
            # request must also fit within the Bot API upload limit.
            for batch_index, (path_batch, type_batch) in enumerate(
                self._visual_media_batches(media_paths, media_types)
            ):
                batch_caption = caption if batch_index == 0 else ''
                if len(path_batch) == 1:
                    media_type = type_batch[0]
                    metadata = metadata_by_path.get(str(path_batch[0]), {})
                    data = {'chat_id': chat_id, 'caption': batch_caption, 'parse_mode': 'HTML'}
                    if media_type == 'video':
                        data.update(self._video_options(metadata))
                    with path_batch[0].open('rb') as media_file:
                        response = await asyncio.to_thread(
                            requests.post,
                            f"{self.base_url}/send{'Photo' if media_type == 'photo' else 'Video'}",
                            data=data,
                            files={media_type: (path_batch[0].name, media_file)},
                            timeout=MEDIA_UPLOAD_TIMEOUT,
                        )
                    batch_results = [response.json()['result']] if response.status_code == 200 else []
                else:
                    media = []
                    files = {}
                    open_files = []
                    try:
                        for index, (media_path, media_type) in enumerate(zip(path_batch, type_batch)):
                            key = f'media{index}'
                            media_file = media_path.open('rb')
                            open_files.append(media_file)
                            item = {'type': media_type, 'media': f'attach://{key}'}
                            if media_type == 'video':
                                item.update(self._video_options(metadata_by_path.get(str(media_path), {})))
                            if index == 0 and batch_caption:
                                item.update({'caption': batch_caption, 'parse_mode': 'HTML'})
                            media.append(item)
                            files[key] = (media_path.name, media_file)
                        response = await asyncio.to_thread(
                            requests.post, f'{self.base_url}/sendMediaGroup',
                            data={'chat_id': chat_id, 'media': json.dumps(media)}, files=files,
                            timeout=MEDIA_UPLOAD_TIMEOUT,
                        )
                    finally:
                        for media_file in open_files:
                            media_file.close()
                    batch_results = response.json()['result'] if response.status_code == 200 else []
                if response.status_code != 200:
                    batch_size = sum(path.stat().st_size for path in path_batch)
                    logger.error(
                        'Failed to send media batch (%d file(s), %.1f MiB): %s',
                        len(path_batch), batch_size / 1024 / 1024, response.text,
                    )
                    self.record_delivery_failure(chat_id, response.text)
                    return False, None
                if len(batch_results) != len(path_batch):
                    logger.error('Telegram returned an incomplete media group')
                    return False, None
                results.extend(batch_results)

            items = []
            for media_path, media_type, result in zip(media_paths, media_types, results):
                file_id = result['photo'][-1]['file_id'] if media_type == 'photo' else result['video']['file_id']
                item = {'type': media_type, 'file_id': file_id}
                if media_type == 'video':
                    item.update(self._video_options(metadata_by_path.get(str(media_path), {})))
                geometry = result['photo'][-1] if media_type == 'photo' else result['video']
                for key in ('width', 'height'):
                    value = geometry.get(key)
                    if isinstance(value, (int, float)) and value > 0:
                        item[key] = int(value)
                items.append(item)
                message_ids.append(result['message_id'])
            logger.info('Media post sent: %d attachment(s)', len(items))
        except (KeyError, TypeError, ValueError) as error:
            logger.error('Could not read media file ID from Telegram response: %s', redact_secret(error))
            return False, None
        except Exception as error:
            logger.error('Error sending media files: %s', redact_secret(error))
            return False, None

        return True, {'items': items, 'message_ids': message_ids}

    @staticmethod
    def _visual_media_type(media_path) -> Optional[str]:
        if media_path.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'}:
            return 'photo'
        if media_path.suffix.lower() in {'.mp4', '.mov', '.avi', '.mkv'}:
            return 'video'
        return None

    @staticmethod
    def _video_options(metadata: dict) -> dict:
        """Tell Telegram the source geometry instead of relying on autodetection."""
        # This dictionary is encoded into the ``media`` JSON payload for
        # sendMediaGroup, where Telegram requires a JSON boolean—not a string.
        options = {'supports_streaming': True}
        for source_key, target_key in (('width', 'width'), ('height', 'height'), ('duration', 'duration')):
            value = metadata.get(source_key)
            if isinstance(value, (int, float)) and value > 0:
                options[target_key] = int(value)
        return options

    @staticmethod
    def _visual_media_batches(media_paths: list, media_types: list[Optional[str]]):
        """Split visual attachments by Telegram's hosted upload limits."""
        paths_batch = []
        types_batch = []
        batch_size = 0
        for media_path, media_type in zip(media_paths, media_types):
            size = media_path.stat().st_size
            if paths_batch and (
                len(paths_batch) == 10
                or batch_size + size > MAX_MEDIA_GROUP_BYTES
            ):
                yield paths_batch, types_batch
                paths_batch, types_batch, batch_size = [], [], 0
            paths_batch.append(media_path)
            types_batch.append(media_type)
            batch_size += size
        if paths_batch:
            yield paths_batch, types_batch

    async def send_revised_media(self, text: str, media_reference: dict, chat_id: int) -> bool:
        """Send the stored visual post again, preserving its album layout."""
        items = media_reference.get('items')
        if items:
            caption = markdown_to_telegram_html(text)
            if len(caption) > 1024:
                if not await self._send_text(text, chat_id):
                    return False
                caption = ''
            try:
                if any(item.get('type') not in {'photo', 'video'} or not item.get('file_id') for item in items):
                    logger.error('Invalid saved media item')
                    return False
                sent_batches = []
                for offset in range(0, len(items), 10):
                    batch = items[offset:offset + 10]
                    batch_caption = caption if offset == 0 else ''
                    if len(batch) == 1:
                        item = batch[0]
                        data = {'chat_id': chat_id, item['type']: item['file_id'], 'caption': batch_caption, 'parse_mode': 'HTML'}
                        if item['type'] == 'video':
                            data.update(self._video_options(item))
                        response = await asyncio.to_thread(
                            requests.post,
                            f"{self.base_url}/send{'Photo' if item['type'] == 'photo' else 'Video'}",
                            data=data,
                            timeout=30,
                        )
                    else:
                        media = []
                        for index, item in enumerate(batch):
                            group_item = {'type': item['type'], 'media': item['file_id']}
                            if item['type'] == 'video':
                                group_item.update(self._video_options(item))
                            if index == 0 and batch_caption:
                                group_item.update({'caption': batch_caption, 'parse_mode': 'HTML'})
                            media.append(group_item)
                        response = await asyncio.to_thread(
                            requests.post, f'{self.base_url}/sendMediaGroup',
                            data={'chat_id': chat_id, 'media': json.dumps(media)}, timeout=30,
                        )
                    if response.status_code != 200:
                        logger.error('Failed to resend media: %s', redact_secret(response.text))
                        return False
                    sent_batches.append(response)
                return bool(sent_batches)
            except Exception as error:
                logger.error('Error resending media: %s', redact_secret(error))
                return False

        # Compatibility with posts created before all-file delivery was added.
        media_type = media_reference.get('type')
        file_id = media_reference.get('file_id')
        if media_type not in {'photo', 'video'} or not file_id:
            logger.error("Invalid saved media reference")
            return False

        url = f"{self.base_url}/send{'Photo' if media_type == 'photo' else 'Video'}"
        data = {
            'chat_id': chat_id,
            media_type: file_id,
            'caption': markdown_to_telegram_html(text),
            'parse_mode': 'HTML',
        }
        try:
            response = await asyncio.to_thread(requests.post, url, data=data)
            if response.status_code == 200:
                logger.info("Revised media message sent successfully")
                return True
            logger.error("Failed to send revised media: %s", redact_secret(response.text))
            return False
        except Exception as error:
            logger.error("Error sending revised media: %s", redact_secret(error))
            return False

    async def delete_messages(self, chat_id: int, message_ids: list[int]) -> None:
        """Remove a rejected post and its action panel from the private bot chat."""
        for message_id in set(message_ids):
            try:
                response = await asyncio.to_thread(requests.post, f'{self.base_url}/deleteMessage', data={
                    'chat_id': chat_id, 'message_id': message_id,
                }, timeout=15)
                response.raise_for_status()
            except Exception as error:
                logger.warning('Could not delete message %s: %s', message_id, redact_secret(error))
