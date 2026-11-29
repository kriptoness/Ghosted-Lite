"""Standalone Telegram bot with a visual main menu.

Run:
    python3 Meta/Visual.py

Required .env value:
    VISUAL_TELEGRAM_BOT_TOKEN=123456:ABC...
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import dotenv_values, load_dotenv

from network_proxy import configure_outbound_proxy


BASE_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = BASE_DIR / ".env"
load_dotenv(ENV_FILE, override=True)
configure_outbound_proxy()
ENV_VALUES = dotenv_values(ENV_FILE)

BOT_TOKEN = (
    os.getenv("VISUAL_TELEGRAM_BOT_TOKEN")
    or ENV_VALUES.get("VISUAL_TELEGRAM_BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or ENV_VALUES.get("TELEGRAM_BOT_TOKEN")
)
BOT_API_BASE_URL = (
    os.getenv("VISUAL_TELEGRAM_BOT_API_BASE_URL")
    or ENV_VALUES.get("VISUAL_TELEGRAM_BOT_API_BASE_URL")
    or "https://api.telegram.org"
).rstrip("/")
REQUEST_TIMEOUT = 30

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("visual_bot")


class VisualTelegramBot:
    """Small working Telegram bot with a main menu and inline navigation."""

    def __init__(self, token: str) -> None:
        self.base_url = f"{BOT_API_BASE_URL}/bot{token}"
        self.offset: int | None = None
        # 0 = Telegram, 1 = Instagram, 2 = Threads
        self.menu_index = 0
        self.menu_enabled = {
            0: True,
            1: True,
            2: True,
        }

    def api(self, method: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        response = requests.post(
            f"{self.base_url}/{method}",
            data=data or {},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        if not payload.get("ok"):
            raise RuntimeError(payload)
        return payload

    def configure_commands(self) -> None:
        commands = [
            {"command": "start", "description": "Открыть главное меню"},
            {"command": "menu", "description": "Показать меню"},
            {"command": "help", "description": "Помощь"},
        ]
        self.api("setMyCommands", {"commands": json.dumps(commands, ensure_ascii=False)})

    def main_keyboard(self) -> str:
        switch_text = "✅ Вкл" if self.menu_enabled[self.menu_index] else "❌ Выкл"
        left_button, right_button = self.navigation_buttons()
        return json.dumps(
            {
                "inline_keyboard": [
                    [
                        left_button,
                        {"text": switch_text, "callback_data": "toggle_switch"},
                        right_button,
                    ],
                    [
                        {"text": "Что умеет бот", "callback_data": "about"},
                        {"text": "Статус", "callback_data": "status"},
                    ],
                    [
                        {"text": "Каналы", "callback_data": "channels"},
                        {"text": "Помощь", "callback_data": "help"},
                    ],
                    [
                        {"text": "Мой ID", "callback_data": "my_id"},
                    ],
                ]
            },
            ensure_ascii=False,
        )

    def send_message(self, chat_id: int, text: str, reply_markup: str | None = None) -> None:
        data = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            data["reply_markup"] = reply_markup
        self.api("sendMessage", data)

    def edit_message(self, chat_id: int, message_id: int, text: str, reply_markup: str | None = None) -> None:
        data = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            data["reply_markup"] = reply_markup
        self.api("editMessageText", data)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self.api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    def send_main_menu(self, chat_id: int) -> None:
        self.menu_index = 0
        self.send_message(chat_id, self.current_menu_text(), self.main_keyboard())

    @staticmethod
    def back_keyboard() -> str:
        return json.dumps(
            {"inline_keyboard": [[{"text": "Назад в меню", "callback_data": "menu"}]]},
            ensure_ascii=False,
        )

    def handle_message(self, message: dict[str, Any]) -> None:
        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()

        if text in {"/start", "/menu"}:
            self.send_main_menu(chat_id)
            return

        if text == "/help":
            self.send_message(chat_id, self.help_text(), self.back_keyboard())
            return

        self.send_message(
            chat_id,
            "Я понял сообщение. Чтобы выбрать действие, открой главное меню.",
            self.main_keyboard(),
        )

    def handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = callback["id"]
        data = callback.get("data", "menu")
        message = callback["message"]
        chat_id = message["chat"]["id"]
        message_id = message["message_id"]
        user_id = callback["from"]["id"]

        if data.startswith("menu:"):
            self.menu_index = int(data.split(":", 1)[1])
            data = "menu"

        if data == "toggle_switch":
            self.menu_enabled[self.menu_index] = not self.menu_enabled[self.menu_index]
            data = "menu"

        pages = {
            "menu": (
                self.current_menu_text(),
                self.main_keyboard(),
            ),
            "about": (
                "<b>Что умеет бот</b>\n\n"
                "• Показывает главное меню\n"
                "• Отвечает на команды /start, /menu и /help\n"
                "• Обрабатывает inline-кнопки\n"
                "• Может стать основой для панели управления каналами, постами и настройками",
                self.back_keyboard(),
            ),
            "status": (
                "<b>Статус</b>\n\n"
                "Бот запущен и принимает сообщения.\n"
                f"Время проверки: {time.strftime('%Y-%m-%d %H:%M:%S')}",
                self.back_keyboard(),
            ),
            "channels": (
                "<b>Каналы</b>\n\n"
                "Этот раздел готов для подключения списка каналов проекта.\n"
                "Дальше сюда можно добавить кнопки: добавить канал, удалить канал, выбрать канал публикации.",
                self.back_keyboard(),
            ),
            "help": (self.help_text(), self.back_keyboard()),
            "my_id": (
                "<b>Твой Telegram ID</b>\n\n"
                f"<code>{user_id}</code>\n\n"
                "Его можно использовать в .env как TELEGRAM_USER_ID.",
                self.back_keyboard(),
            ),
        }

        text, keyboard = pages.get(data, pages["menu"])
        self.edit_message(chat_id, message_id, text, keyboard)
        self.answer_callback(callback_id)

    @staticmethod
    def help_text() -> str:
        return (
            "<b>Помощь</b>\n\n"
            "/start - запустить бота\n"
            "/menu - открыть главное меню\n"
            "/help - показать справку\n\n"
            "Если хочешь расширить бота, начни с кнопок в main_keyboard() "
            "и обработчиков в handle_callback()."
        )

    def current_menu_text(self) -> str:
        switch_status = "включен" if self.menu_enabled[self.menu_index] else "выключен"
        menus = [
            (
                "<b>Telegram</b>\n\n"
                "Раздел для Telegram-настроек и управления ботом.\n\n"
                f"Переключатель: <b>{switch_status}</b>"
            ),
            (
                "<b>Instagram</b>\n\n"
                "Раздел для Instagram-настроек и будущих действий.\n\n"
                f"Переключатель: <b>{switch_status}</b>"
            ),
            (
                "<b>Threads</b>\n\n"
                "Раздел для Threads-настроек и будущих действий.\n\n"
                f"Переключатель: <b>{switch_status}</b>"
            ),
        ]
        return menus[self.menu_index]

    def navigation_buttons(self) -> tuple[dict[str, str], dict[str, str]]:
        if self.menu_index == 0:
            return (
                {"text": "Instagram", "callback_data": "menu:1"},
                {"text": "Threads", "callback_data": "menu:2"},
            )
        if self.menu_index == 1:
            return (
                {"text": "Telegram", "callback_data": "menu:0"},
                {"text": "Threads", "callback_data": "menu:2"},
            )
        return (
            {"text": "Telegram", "callback_data": "menu:0"},
            {"text": "Instagram", "callback_data": "menu:1"},
        )

    def get_updates(self) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": 25}
        if self.offset is not None:
            payload["offset"] = self.offset
        return self.api("getUpdates", payload)["result"]

    def run(self) -> None:
        self.configure_commands()
        logger.info("Visual Telegram bot started")

        while True:
            try:
                for update in self.get_updates():
                    self.offset = update["update_id"] + 1
                    if "message" in update:
                        self.handle_message(update["message"])
                    elif "callback_query" in update:
                        self.handle_callback(update["callback_query"])
            except KeyboardInterrupt:
                logger.info("Visual Telegram bot stopped")
                break
            except Exception as error:
                logger.exception("Bot polling error: %s", error)
                time.sleep(2)


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Добавьте VISUAL_TELEGRAM_BOT_TOKEN в .env")

    VisualTelegramBot(BOT_TOKEN).run()


if __name__ == "__main__":
    main()
