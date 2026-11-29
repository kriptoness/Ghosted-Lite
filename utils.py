"""Small shared formatting and safety helpers."""

import html
import os
import re
from urllib.parse import quote

import requests


def redact_secret(value: object) -> str:
    """Prevent API keys and bot tokens from being written to logs."""
    text = str(value)
    for secret in (
        os.getenv('TELEGRAM_BOT_TOKEN'), os.getenv('TELEGRAM_API_HASH'),
        os.getenv('MARKETER_TELEGRAM_API_HASH'), os.getenv('GROQ_API_KEY'),
        os.getenv('GROQ_API_KEY_BACKUP'), os.getenv('TAVILY_API_KEY'),
        os.getenv('POLLINATIONS_API_KEY'), os.getenv('SOCKS5_USERNAME'),
        os.getenv('SOCKS5_PASSWORD'), quote(os.getenv('SOCKS5_USERNAME', ''), safe=''),
        quote(os.getenv('SOCKS5_PASSWORD', ''), safe=''),
    ):
        if secret:
            text = text.replace(secret, '[REDACTED]')
    return text


def is_limit_response(response: requests.Response) -> bool:
    if response.status_code in {429, 432, 433}:
        return True
    body = response.text.lower()
    return any(marker in body for marker in (
        'rate limit', 'quota', 'too many requests', 'usage limit', 'access denied', 'forbidden',
    ))


def markdown_to_telegram_html(text: str) -> str:
    """Convert the Markdown formatting used in posts to Telegram's HTML subset."""
    link_pattern = re.compile(r'\[([^\]]+)\]\((https?://[^\s)]+)\)')
    bold_pattern = re.compile(r'\*\*(.+?)\*\*')

    def format_text(value: str) -> str:
        return bold_pattern.sub(r'<b>\1</b>', html.escape(value))

    formatted_parts = []
    position = 0
    for match in link_pattern.finditer(text):
        formatted_parts.append(format_text(text[position:match.start()]))
        formatted_parts.append(
            f'<a href="{html.escape(match.group(2), quote=True)}">{format_text(match.group(1))}</a>'
        )
        position = match.end()
    formatted_parts.append(format_text(text[position:]))
    return ''.join(formatted_parts)
