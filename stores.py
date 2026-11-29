"""JSON-backed application settings and recipient stores."""

import json
import os
import re
from pathlib import Path
from typing import Optional

from dotenv import dotenv_values

from config import DEFAULT_PUBLISH_CHANNEL, FILTERED_CHANNELS, UNFILTERED_CHANNELS, logger
from prompts import (
    PROMPT_1_FILTER, PROMPT_2_REWRITE, PROMPT_INSTAGRAM, PROMPT_THREADS,
    PROMPT_TIKTOK_IMAGE, PROMPT_TIKTOK_VISUAL,
    PROMPT_REELS_IMAGE, PROMPT_REELS_VISUAL,
)


class EnvironmentStore:
    """Edits the project .env file without exposing sensitive values in the bot."""

    _ASSIGNMENT = re.compile(r'^(?P<prefix>\s*(?:export\s+)?)(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=')
    _SENSITIVE_PARTS = ('KEY', 'TOKEN', 'PASSWORD', 'SECRET', 'HASH', 'PHONE')

    def __init__(self, path: Path):
        self.path = path
        self.values: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            logger.warning('Environment file not found: %s', self.path)
            return
        try:
            self.values = {
                key: value for key, value in dotenv_values(self.path).items()
                if value is not None
            }
        except OSError as error:
            logger.warning('Could not read environment file: %s', error)

    def keys(self) -> list[str]:
        return sorted(self.values)

    @classmethod
    def is_sensitive(cls, key: str) -> bool:
        return any(part in key.upper() for part in cls._SENSITIVE_PARTS)

    def display_value(self, key: str) -> str:
        value = self.values.get(key, '')
        return '••••••••' if self.is_sensitive(key) and value else value or '—'

    def set(self, key: str, value: str) -> None:
        if key not in self.values:
            raise ValueError('Неизвестная переменная окружения')
        if '\n' in value or '\r' in value:
            raise ValueError('Значение должно быть одной строкой')

        try:
            lines = self.path.read_text(encoding='utf-8').splitlines(keepends=True)
            replacement = f'{key}={json.dumps(value, ensure_ascii=False)}\n'
            for index, line in enumerate(lines):
                match = self._ASSIGNMENT.match(line)
                if match and match.group('key') == key:
                    lines[index] = replacement
                    break
            else:
                raise ValueError('Не удалось найти переменную в .env')
            self.path.write_text(''.join(lines), encoding='utf-8')
        except OSError as error:
            raise ValueError('Не удалось сохранить .env') from error

        self.values[key] = value
        os.environ[key] = value


class SubscriberStore:
    """Stores Telegram IDs of people allowed to receive posts."""

    def __init__(self, path: Path, initial_user_id: Optional[int] = None):
        self.path = path
        self.subscribers: dict[int, bool] = {}
        self._load()
        if initial_user_id:
            self.add(initial_user_id)

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, list):
                self.subscribers = {int(user_id): True for user_id in data}
            elif isinstance(data, dict):
                self.subscribers = {
                    int(user_id): bool(settings.get('enabled', True))
                    for user_id, settings in data.items() if isinstance(settings, dict)
                }
            else:
                raise ValueError('Unsupported subscribers format')
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            logger.warning('Could not load subscribers: %s', error)

    def add(self, user_id: int) -> bool:
        if user_id in self.subscribers:
            return False
        self.subscribers[user_id] = True
        self._save()
        return True

    def is_subscribed(self, user_id: int) -> bool:
        return user_id in self.subscribers

    def is_enabled(self, user_id: int) -> bool:
        return self.subscribers.get(user_id, False)

    def set_enabled(self, user_id: int, enabled: bool) -> bool:
        if user_id not in self.subscribers:
            return False
        self.subscribers[user_id] = enabled
        self._save()
        return True

    def enabled_user_ids(self) -> set[int]:
        return {user_id for user_id, enabled in self.subscribers.items() if enabled}

    def _save(self) -> None:
        self.path.write_text(json.dumps(
            {str(user_id): {'enabled': enabled} for user_id, enabled in sorted(self.subscribers.items())},
            ensure_ascii=False, indent=2,
        ), encoding='utf-8')


class ChannelStore:
    """Stores monitored public channels and their filtering mode."""

    FILTERED = 'filtered'
    UNFILTERED = 'unfiltered'

    def __init__(self, path: Path):
        self.path = path
        self.channels = {self.FILTERED: set(), self.UNFILTERED: set()}
        self.publish_channel = self.normalize(DEFAULT_PUBLISH_CHANNEL)
        if path.is_file():
            self._load()
        else:
            self.channels[self.FILTERED] = set(FILTERED_CHANNELS)
            self.channels[self.UNFILTERED] = set(UNFILTERED_CHANNELS)
            self._save()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            for category in (self.FILTERED, self.UNFILTERED):
                self.channels[category] = {self.normalize(name) for name in data.get(category, [])}
            saved_publish_channel = data.get('publish_channel')
            if isinstance(saved_publish_channel, str):
                self.publish_channel = self.normalize(saved_publish_channel)
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            logger.warning('Could not load channels: %s', error)

    @staticmethod
    def normalize(channel: str) -> str:
        # Telegram usernames are case-insensitive.  Keeping one canonical
        # lowercase form prevents a fetched entity such as ``@RetailRus``
        # from being treated as a different source than ``@retailrus`` in
        # channels.json.
        username = channel.strip().removeprefix('@').lower()
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{4,31}', username):
            raise ValueError('Введите публичный username канала, например @my_channel')
        return f'@{username}'

    def add(self, category: str, channel: str) -> bool:
        channel = self.normalize(channel)
        if channel in self.channels[category]:
            return False
        other = self.UNFILTERED if category == self.FILTERED else self.FILTERED
        self.channels[other].discard(channel)
        self.channels[category].add(channel)
        self._save()
        return True

    def remove(self, category: str, channel: str) -> bool:
        channel = self.normalize(channel)
        if channel not in self.channels[category]:
            return False
        self.channels[category].remove(channel)
        self._save()
        return True

    def category_for(self, channel: Optional[str]) -> Optional[str]:
        if not channel:
            return None
        try:
            channel = self.normalize(channel)
        except ValueError:
            return None
        return next((category for category, channels in self.channels.items() if channel in channels), None)

    def list_channels(self, category: str) -> list[str]:
        return sorted(self.channels[category], key=str.lower)

    def set_publish_channel(self, channel: str) -> None:
        self.publish_channel = self.normalize(channel)
        self._save()

    def _save(self) -> None:
        data = {category: self.list_channels(category) for category in self.channels}
        data['publish_channel'] = self.publish_channel
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


class SocialDefaultsStore:
    """Stores which platform-specific AI workflows are enabled by default."""

    PLATFORMS = ('telegram', 'instagram', 'threads', 'tiktok', 'reels')
    DEFAULTS = {**dict.fromkeys(PLATFORMS, True), 'reels': False}

    def __init__(self, path: Path):
        self.path = path
        self.enabled = dict(self.DEFAULTS)
        self._loaded_mtime_ns: Optional[int] = None
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            self._save()
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Unsupported social defaults format')
            self.enabled = {
                platform: bool(data.get(platform, self.DEFAULTS[platform]))
                for platform in self.PLATFORMS
            }
            self._loaded_mtime_ns = self.path.stat().st_mtime_ns
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            logger.warning('Could not load social defaults: %s', error)

    def _refresh_if_changed(self) -> None:
        try:
            if self.path.is_file() and self.path.stat().st_mtime_ns != self._loaded_mtime_ns:
                self._load()
        except OSError as error:
            logger.warning('Could not check social defaults file: %s', error)

    def is_enabled(self, platform: str) -> bool:
        self._refresh_if_changed()
        if platform not in self.enabled:
            raise ValueError('Неизвестная социальная сеть')
        return self.enabled[platform]

    def enabled_platforms(self) -> list[str]:
        self._refresh_if_changed()
        return [platform for platform in self.PLATFORMS if self.enabled[platform]]

    def toggle(self, platform: str) -> bool:
        self._refresh_if_changed()
        if platform not in self.enabled:
            raise ValueError('Неизвестная социальная сеть')
        return self.set_enabled(platform, not self.enabled[platform])

    def set_enabled(self, platform: str, enabled: bool) -> bool:
        if platform not in self.enabled:
            raise ValueError('Неизвестная социальная сеть')
        self.enabled[platform] = bool(enabled)
        self._save()
        return self.enabled[platform]

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.enabled, ensure_ascii=False, indent=2), encoding='utf-8')
        self._loaded_mtime_ns = self.path.stat().st_mtime_ns


class PromptStore:
    """Persists editable prompts used across post preparation and previews."""

    FILTER = 'filter'
    REWRITE = 'rewrite'
    INSTAGRAM = 'instagram'
    THREADS = 'threads'
    TIKTOK_VISUAL = 'tiktok_visual'
    TIKTOK_IMAGE = 'tiktok_image'
    REELS_VISUAL = 'reels_visual'
    REELS_IMAGE = 'reels_image'

    REQUIRED_PLACEHOLDERS = {
        FILTER: '{message_text}',
        REWRITE: '{message_text}',
        INSTAGRAM: '{message_text}',
        THREADS: '{message_text}',
        TIKTOK_VISUAL: '{message_text}',
        TIKTOK_IMAGE: '{visual}',
        REELS_VISUAL: '{message_text}',
        REELS_IMAGE: '{visual}',
    }

    def __init__(self, path: Path):
        self.path = path
        self._loaded_mtime_ns: Optional[int] = None
        self.prompts = {
            self.FILTER: PROMPT_1_FILTER,
            self.REWRITE: PROMPT_2_REWRITE,
            self.INSTAGRAM: PROMPT_INSTAGRAM,
            self.THREADS: PROMPT_THREADS,
            self.TIKTOK_VISUAL: PROMPT_TIKTOK_VISUAL,
            self.TIKTOK_IMAGE: PROMPT_TIKTOK_IMAGE,
            self.REELS_VISUAL: PROMPT_REELS_VISUAL,
            self.REELS_IMAGE: PROMPT_REELS_IMAGE,
        }
        self._load()
        self._save()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(saved, dict):
                raise ValueError('Unsupported prompts format')
            for category in self.prompts:
                placeholder = self.REQUIRED_PLACEHOLDERS[category]
                if isinstance(saved.get(category), str) and placeholder in saved[category]:
                    self.prompts[category] = saved[category]
            self._loaded_mtime_ns = self.path.stat().st_mtime_ns
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            logger.warning('Could not load prompts: %s', error)

    def get(self, category: str) -> str:
        try:
            if self.path.is_file() and self.path.stat().st_mtime_ns != self._loaded_mtime_ns:
                self._load()
        except OSError as error:
            logger.warning('Could not check for externally updated prompts: %s', error)
        return self.prompts[category]

    def set(self, category: str, prompt: str) -> None:
        prompt = prompt.strip()
        if category not in self.prompts:
            raise ValueError('Неизвестный тип промпта')
        placeholder = self.REQUIRED_PLACEHOLDERS[category]
        if placeholder not in prompt:
            raise ValueError(f'В промпте должна быть переменная {placeholder}')
        if len(prompt) > 12_000:
            raise ValueError('Промпт не должен превышать 12 000 символов')
        self.prompts[category] = prompt
        self._save()

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.prompts, ensure_ascii=False, indent=2), encoding='utf-8')
        self._loaded_mtime_ns = self.path.stat().st_mtime_ns


class StatisticsStore:
    """Persists global and per-source moderation/publication counters."""

    COUNTERS = ('rejected', 'edited', 'published', 'checked')
    CHANNEL_COUNTERS = (*COUNTERS, 'filtered')

    def __init__(self, path: Path):
        self.path = path
        self.stats = {counter: 0 for counter in self.COUNTERS}
        self.filtered = 0
        self.channel_stats: dict[str, dict[str, int]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                self.stats = {counter: max(0, int(data.get(counter, 0))) for counter in self.COUNTERS}
                self.filtered = max(0, int(data.get('filtered', 0)))
                saved_channels = data.get('channels', {})
                if isinstance(saved_channels, dict):
                    self.channel_stats = {
                        str(channel): {
                            counter: max(0, int(values.get(counter, 0)))
                            for counter in self.CHANNEL_COUNTERS
                        }
                        for channel, values in saved_channels.items()
                        if isinstance(channel, str) and isinstance(values, dict)
                    }
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            logger.warning('Could not load statistics: %s', error)

    @staticmethod
    def _normalize_channel(channel: Optional[str]) -> Optional[str]:
        if not isinstance(channel, str) or not channel.strip():
            return None
        value = channel.strip()
        try:
            return ChannelStore.normalize(value)
        except ValueError:
            return value

    def increment(self, counter: str, channel: Optional[str] = None) -> None:
        if counter not in self.CHANNEL_COUNTERS:
            raise ValueError('Неизвестный счётчик статистики')
        if counter == 'filtered':
            self.filtered += 1
        else:
            self.stats[counter] += 1
        normalized_channel = self._normalize_channel(channel)
        if normalized_channel:
            counters = self.channel_stats.setdefault(
                normalized_channel, {name: 0 for name in self.CHANNEL_COUNTERS},
            )
            counters[counter] += 1
        self._save()

    def channels_snapshot(self, monitored_channels=()) -> dict[str, dict[str, int]]:
        """Include monitored channels with zero activity and retain historical sources."""
        result = {
            channel: {counter: values.get(counter, 0) for counter in self.CHANNEL_COUNTERS}
            for channel, values in self.channel_stats.items()
        }
        for channel in monitored_channels:
            normalized = self._normalize_channel(channel)
            if normalized:
                result.setdefault(normalized, {counter: 0 for counter in self.CHANNEL_COUNTERS})
        return dict(sorted(result.items(), key=lambda item: item[0].lower()))

    def reset(self) -> None:
        self.stats = {counter: 0 for counter in self.COUNTERS}
        self.filtered = 0
        self.channel_stats = {}
        self._save()

    def totals_snapshot(self) -> dict[str, int]:
        return {**self.stats, 'filtered': self.filtered}

    def _save(self) -> None:
        data = dict(self.stats)
        data['filtered'] = self.filtered
        data['channels'] = self.channel_stats
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
