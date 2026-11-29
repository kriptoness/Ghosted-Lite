"""Platform draft data. No publication, account login, or fabricated metrics."""

from __future__ import annotations

from html.parser import HTMLParser
import re

from utils import markdown_to_telegram_html


SOCIAL_PLATFORMS = ('instagram', 'threads')
# Existing project budgets for ordinary feed captions (not long-text attachments).
TEXT_BUDGETS = {'instagram': 2200, 'threads': 500}
VERSION_STATUSES = {'adapted', 'source', 'failed', 'empty', 'needs_review'}


def platform_text_length(platform: str, text: str) -> int:
    """Count text against the platform's publishing API budget."""
    if platform != 'threads':
        return len(text)
    # Threads documents emoji as UTF-8 bytes. Other code points count as one;
    # include joiners, selectors, modifiers and tag chars in emoji sequences.
    def emoji_component(char: str) -> bool:
        code = ord(char)
        return (
            0x1F000 <= code <= 0x1FAFF
            or 0x1FC00 <= code <= 0x1FFFD
            or 0x2600 <= code <= 0x27BF
            or 0x2300 <= code <= 0x23FF
            or 0x2B00 <= code <= 0x2BFF
            or 0x1F1E6 <= code <= 0x1F1FF
            or 0x1F3FB <= code <= 0x1F3FF
            or 0xE0020 <= code <= 0xE007F
            or code in {0x200D, 0x20E3, 0xFE0E, 0xFE0F}
        )

    return sum(len(char.encode('utf-8')) if emoji_component(char) else 1 for char in text)


def plain_post_text(text: str) -> str:
    """Drop Telegram bold syntax while preserving Markdown link destinations."""
    class PlainText(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts, self.link = [], None

        def handle_starttag(self, tag, attrs):
            if tag == 'a':
                self.link = (dict(attrs).get('href', ''), len(self.parts))

        def handle_data(self, value):
            self.parts.append(value)

        def handle_endtag(self, tag):
            if tag == 'a' and self.link:
                url, start = self.link
                if url and url not in ''.join(self.parts[start:]):
                    self.parts.append(f' ({url})')
                self.link = None

    parser = PlainText()
    parser.feed(markdown_to_telegram_html(text))
    parser.close()
    return ''.join(parser.parts).strip()


def source_versions(text: str, status: str = 'source') -> dict:
    plain = plain_post_text(text)
    return {platform: {'text': plain, 'status': status if plain else 'empty'}
            for platform in SOCIAL_PLATFORMS}


def normalize_versions(text: str, versions: dict | None = None) -> dict:
    result = source_versions(text)
    for platform in SOCIAL_PLATFORMS:
        item = (versions or {}).get(platform)
        if not isinstance(item, dict) or not isinstance(item.get('text'), str):
            continue
        status = item.get('status', 'source')
        if status not in VERSION_STATUSES:
            status = 'source'
        body = item['text'].strip()
        if not body and text.strip():
            result[platform]['status'] = 'failed'
            continue
        result[platform] = {'text': body, 'status': status if body else 'empty'}
    return result


def adapted_versions(source: str, generated: dict) -> dict:
    """Validate each platform separately; never silently truncate the user's post."""
    result = source_versions(source, 'failed')
    for platform in SOCIAL_PLATFORMS:
        body = generated.get(platform)
        if not isinstance(body, str) or not body.strip():
            continue
        body = plain_post_text(body)
        result[platform] = {
            'text': body,
            'status': ('adapted' if platform_text_length(platform, body) <= TEXT_BUDGETS[platform]
                       else 'needs_review'),
        }
    return result


def validate_profile_field(platform: str, field: str, value: str) -> str:
    if platform not in SOCIAL_PLATFORMS or field not in {'username', 'display_name'}:
        raise ValueError('Неизвестное поле профиля')
    value = value.strip()
    if value == '-':
        return ''
    if field == 'username':
        value = value.removeprefix('@')
        if value and not re.fullmatch(r'[A-Za-z0-9._]{1,30}', value):
            raise ValueError('Введите @имя: до 30 латинских букв, цифры, точки или подчёркивания, без ссылки.')
    elif len(value) > 100 or any(ord(char) < 32 for char in value):
        raise ValueError('Имя должно быть в одну строку, не длиннее 100 символов.')
    return value
