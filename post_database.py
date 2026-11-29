"""SQLite schema for Ghosted's temporary post action buffer."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from social_preview import SOCIAL_PLATFORMS, VERSION_STATUSES, normalize_versions, validate_profile_field


POST_TTL_HOURS = 14


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS posts (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    source_link TEXT NOT NULL,
    source_channel TEXT,
    source_message_id INTEGER,
    source_group_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'published', 'rejected')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_posts_status_created_at
    ON posts(status, created_at);

CREATE TABLE IF NOT EXISTS post_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_token TEXT NOT NULL REFERENCES posts(token) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    media_type TEXT NOT NULL CHECK (media_type IN ('photo', 'video')),
    file_id TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    duration INTEGER,
    UNIQUE(post_token, position)
);

CREATE TABLE IF NOT EXISTS post_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_token TEXT NOT NULL REFERENCES posts(token) ON DELETE CASCADE,
    message_id INTEGER NOT NULL,
    UNIQUE(post_token, message_id)
);

CREATE TABLE IF NOT EXISTS post_platform_versions (
    post_token TEXT NOT NULL REFERENCES posts(token) ON DELETE CASCADE,
    platform TEXT NOT NULL CHECK (platform IN ('instagram', 'threads')),
    text TEXT NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY(post_token, platform)
);

CREATE TABLE IF NOT EXISTS preview_profiles (
    user_id INTEGER NOT NULL,
    platform TEXT NOT NULL CHECK (platform IN ('instagram', 'threads')),
    username TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(user_id, platform)
);

CREATE TABLE IF NOT EXISTS post_social_publications (
    post_token TEXT NOT NULL REFERENCES posts(token) ON DELETE CASCADE,
    platform TEXT NOT NULL CHECK (platform IN ('instagram', 'threads')),
    status TEXT NOT NULL CHECK (status IN ('publishing', 'published', 'failed')),
    external_post_id TEXT,
    error_message TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY(post_token, platform)
);

CREATE TABLE IF NOT EXISTS post_telegram_publications (
    post_token TEXT PRIMARY KEY REFERENCES posts(token) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('publishing', 'published', 'failed')),
    error_message TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect_database(path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled."""
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return connection


def initialize_database(path: Path | str) -> None:
    """Create the temporary post-buffer schema if it does not exist."""
    with connect_database(path) as connection:
        connection.executescript(SCHEMA_SQL)


def cleanup_expired_posts(connection: sqlite3.Connection, ttl_hours: int = POST_TTL_HOURS) -> int:
    """Delete completed posts and pending posts older than the moderation TTL."""
    cursor = connection.execute(
        """
        DELETE FROM posts
        WHERE status IN ('published', 'rejected')
           OR created_at < datetime('now', ?)
        """,
        (f'-{ttl_hours} hours',),
    )
    return cursor.rowcount


@dataclass(frozen=True)
class StoredMediaItem:
    """One reusable Telegram Bot API media reference."""

    type: str
    file_id: str
    width: Optional[int] = None
    height: Optional[int] = None
    duration: Optional[int] = None

    @classmethod
    def from_dict(cls, item: dict) -> 'StoredMediaItem':
        return cls(
            type=item['type'],
            file_id=item['file_id'],
            width=item.get('width'),
            height=item.get('height'),
            duration=item.get('duration'),
        )

    def to_dict(self) -> dict:
        data = {'type': self.type, 'file_id': self.file_id}
        for key in ('width', 'height', 'duration'):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data


@dataclass(frozen=True)
class StoredPost:
    """A pending post that can be restored after a process restart."""

    token: str
    user_id: int
    text: str
    source_link: str
    media_items: tuple[StoredMediaItem, ...] = ()
    message_ids: tuple[int, ...] = ()
    source_channel: Optional[str] = None
    source_message_id: Optional[int] = None
    source_group_id: Optional[str] = None
    platform_versions: dict = field(default_factory=dict)

    @classmethod
    def from_action_payload(
        cls,
        token: str,
        post_text: str,
        source_link: str,
        user_id: int,
        media_reference: Optional[dict] = None,
        message_ids: Optional[list[int]] = None,
        source_channel: Optional[str] = None,
        source_message_id: Optional[int] = None,
        source_group_id: Optional[str] = None,
        platform_versions: Optional[dict] = None,
    ) -> 'StoredPost':
        media_items = tuple(
            StoredMediaItem.from_dict(item)
            for item in (media_reference or {}).get('items', [])
        )
        saved_message_ids = tuple(message_ids or (media_reference or {}).get('message_ids', []))
        return cls(
            token=token,
            user_id=user_id,
            text=post_text,
            source_link=source_link,
            media_items=media_items,
            message_ids=saved_message_ids,
            source_channel=source_channel,
            source_message_id=source_message_id,
            source_group_id=source_group_id,
            platform_versions=normalize_versions(post_text, platform_versions),
        )

    def to_action_payload(self) -> dict:
        media_reference = None
        if self.media_items:
            media_reference = {
                'items': [item.to_dict() for item in self.media_items],
                'message_ids': list(self.message_ids),
            }
        return {
            'text': self.text,
            'source_link': self.source_link,
            'media_reference': media_reference,
            'user_id': self.user_id,
            'message_ids': list(self.message_ids),
            'source_channel': self.source_channel,
            'source_message_id': self.source_message_id,
            'source_group_id': self.source_group_id,
            'platform_versions': self.platform_versions,
        }


class PostStore:
    """SQLite-backed temporary storage for Telegram action buttons."""

    def __init__(self, path: Path | str, ttl_hours: int = POST_TTL_HOURS):
        self.path = path
        self.ttl_hours = ttl_hours
        initialize_database(path)

    def save(self, post: StoredPost) -> None:
        """Insert or replace one pending post and its related Telegram refs."""
        with connect_database(self.path) as connection:
            connection.execute(
                """
                INSERT INTO posts (
                    token, user_id, text, source_link, source_channel,
                    source_message_id, source_group_id, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', datetime('now'))
                ON CONFLICT(token) DO UPDATE SET
                    user_id = excluded.user_id,
                    text = excluded.text,
                    source_link = excluded.source_link,
                    source_channel = excluded.source_channel,
                    source_message_id = excluded.source_message_id,
                    source_group_id = excluded.source_group_id,
                    status = 'pending',
                    updated_at = datetime('now')
                """,
                (
                    post.token, post.user_id, post.text, post.source_link,
                    post.source_channel, post.source_message_id, post.source_group_id,
                ),
            )
            connection.execute('DELETE FROM post_media WHERE post_token = ?', (post.token,))
            connection.execute('DELETE FROM post_messages WHERE post_token = ?', (post.token,))
            connection.execute('DELETE FROM post_platform_versions WHERE post_token = ?', (post.token,))
            connection.executemany(
                'INSERT INTO post_platform_versions (post_token, platform, text, status) VALUES (?, ?, ?, ?)',
                ((post.token, platform, item['text'], item['status'])
                 for platform, item in normalize_versions(post.text, post.platform_versions).items()),
            )
            connection.executemany(
                """
                INSERT INTO post_media (
                    post_token, position, media_type, file_id, width, height, duration
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (
                        post.token, position, item.type, item.file_id,
                        item.width, item.height, item.duration,
                    )
                    for position, item in enumerate(post.media_items)
                ),
            )
            connection.executemany(
                'INSERT INTO post_messages (post_token, message_id) VALUES (?, ?)',
                ((post.token, message_id) for message_id in post.message_ids),
            )

    def get(self, token: str) -> Optional[dict]:
        """Return a post payload by token, or None if it is missing/expired."""
        self.cleanup()
        with connect_database(self.path) as connection:
            post = connection.execute(
                "SELECT * FROM posts WHERE token = ? AND status = 'pending'",
                (token,),
            ).fetchone()
            if post is None:
                return None
            media_rows = connection.execute(
                """
                SELECT media_type, file_id, width, height, duration
                FROM post_media
                WHERE post_token = ?
                ORDER BY position
                """,
                (token,),
            ).fetchall()
            message_rows = connection.execute(
                """
                SELECT message_id
                FROM post_messages
                WHERE post_token = ?
                ORDER BY id
                """,
                (token,),
            ).fetchall()
            version_rows = connection.execute(
                'SELECT platform, text, status FROM post_platform_versions WHERE post_token = ?', (token,),
            ).fetchall()

        stored_post = StoredPost(
            token=post['token'],
            user_id=post['user_id'],
            text=post['text'],
            source_link=post['source_link'],
            media_items=tuple(
                StoredMediaItem(
                    type=row['media_type'],
                    file_id=row['file_id'],
                    width=row['width'],
                    height=row['height'],
                    duration=row['duration'],
                )
                for row in media_rows
            ),
            message_ids=tuple(row['message_id'] for row in message_rows),
            source_channel=post['source_channel'],
            source_message_id=post['source_message_id'],
            source_group_id=post['source_group_id'],
            platform_versions={row['platform']: {'text': row['text'], 'status': row['status']}
                               for row in version_rows},
        )
        payload = stored_post.to_action_payload()
        payload['preview_profiles'] = self.get_preview_profiles(post['user_id'])
        return payload

    def get_preview_profiles(self, user_id: int) -> dict:
        with connect_database(self.path) as connection:
            rows = connection.execute(
                'SELECT platform, username, display_name FROM preview_profiles WHERE user_id = ?',
                (user_id,),
            ).fetchall()
        result = {platform: {'username': '', 'display_name': ''} for platform in SOCIAL_PLATFORMS}
        result.update({row['platform']: {'username': row['username'], 'display_name': row['display_name']}
                       for row in rows})
        return result

    def set_preview_profile(self, user_id: int, platform: str, name: str, value: str) -> None:
        value = validate_profile_field(platform, name, value)
        # The column is selected only after strict allowlist validation above.
        with connect_database(self.path) as connection:
            connection.execute(
                f'INSERT INTO preview_profiles (user_id, platform, {name}) VALUES (?, ?, ?) '
                f'ON CONFLICT(user_id, platform) DO UPDATE SET {name} = excluded.{name}',
                (user_id, platform, value),
            )

    def set_platform_version(self, token: str, platform: str, text: str, status: str) -> None:
        """Update one saved social draft without touching Telegram or other platforms."""
        if platform not in SOCIAL_PLATFORMS or status not in VERSION_STATUSES or not isinstance(text, str):
            raise ValueError('Некорректная версия для социальной сети')
        with connect_database(self.path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            pending = connection.execute(
                "SELECT 1 FROM posts WHERE token = ? AND status = 'pending'", (token,),
            ).fetchone()
            if pending is None:
                raise ValueError('Пост уже недоступен для редактирования')
            connection.execute(
                'INSERT INTO post_platform_versions (post_token, platform, text, status) '
                'VALUES (?, ?, ?, ?) ON CONFLICT(post_token, platform) DO UPDATE SET '
                'text = excluded.text, status = excluded.status',
                (token, platform, text, status),
            )
            connection.execute(
                "UPDATE posts SET updated_at = datetime('now') WHERE token = ?", (token,),
            )

    def update_telegram_text(self, token: str, text: str) -> None:
        """Update only the pending post's Telegram text, leaving social drafts untouched."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Текст Telegram не должен быть пустым.')
        with connect_database(self.path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            pending = connection.execute(
                "SELECT 1 FROM posts WHERE token = ? AND status = 'pending'", (token,),
            ).fetchone()
            if pending is None:
                raise ValueError('Пост уже недоступен для редактирования')
            connection.execute(
                "UPDATE posts SET text = ?, updated_at = datetime('now') WHERE token = ?",
                (text, token),
            )

    def add_message_id(self, token: str, message_id: int) -> None:
        """Keep every Telegram notification/action message tied to its post."""
        with connect_database(self.path) as connection:
            connection.execute(
                'INSERT OR IGNORE INTO post_messages (post_token, message_id) VALUES (?, ?)',
                (token, message_id),
            )

    def delete(self, token: str) -> bool:
        """Remove a post and its related rows immediately."""
        with connect_database(self.path) as connection:
            cursor = connection.execute('DELETE FROM posts WHERE token = ?', (token,))
            return cursor.rowcount > 0

    def mark_completed(self, token: str, status: str) -> bool:
        """Mark a post as published/rejected so cleanup removes it."""
        if status not in {'published', 'rejected'}:
            raise ValueError('status must be published or rejected')
        with connect_database(self.path) as connection:
            cursor = connection.execute(
                """
                UPDATE posts
                SET status = ?, updated_at = datetime('now')
                WHERE token = ?
                """,
                (status, token),
            )
            return cursor.rowcount > 0

    def claim_social_publication(self, token: str, platform: str) -> str:
        """Atomically prevent duplicate or concurrent publication per platform."""
        if platform not in SOCIAL_PLATFORMS:
            raise ValueError('Unsupported social platform')
        with connect_database(self.path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            pending = connection.execute(
                "SELECT 1 FROM posts WHERE token = ? AND status = 'pending'", (token,),
            ).fetchone()
            if pending is None:
                return 'missing'
            row = connection.execute(
                'SELECT status, updated_at FROM post_social_publications '
                'WHERE post_token = ? AND platform = ?', (token, platform),
            ).fetchone()
            if row and row['status'] == 'published':
                return 'published'
            if row and row['status'] == 'publishing':
                stale = connection.execute(
                    "SELECT ? < datetime('now', '-15 minutes')", (row['updated_at'],),
                ).fetchone()[0]
                if not stale:
                    return 'busy'
            connection.execute(
                "INSERT INTO post_social_publications "
                "(post_token, platform, status, external_post_id, error_message, updated_at) "
                "VALUES (?, ?, 'publishing', NULL, NULL, datetime('now')) "
                "ON CONFLICT(post_token, platform) DO UPDATE SET "
                "status = 'publishing', external_post_id = NULL, error_message = NULL, "
                "updated_at = datetime('now')",
                (token, platform),
            )
            return 'claimed'

    def finish_social_publication(self, token: str, platform: str, status: str,
                                  external_id: str | None = None,
                                  error: str | None = None) -> None:
        """Persist per-platform result without completing or changing Telegram."""
        if platform not in SOCIAL_PLATFORMS or status not in {'published', 'failed'}:
            raise ValueError('Invalid social publication state')
        with connect_database(self.path) as connection:
            connection.execute(
                'UPDATE post_social_publications SET status = ?, external_post_id = ?, '
                "error_message = ?, updated_at = datetime('now') "
                'WHERE post_token = ? AND platform = ?',
                (status, external_id, (error or '')[:400] or None, token, platform),
            )

    def get_social_publication(self, token: str, platform: str) -> Optional[dict]:
        if platform not in SOCIAL_PLATFORMS:
            raise ValueError('Unsupported social platform')
        with connect_database(self.path) as connection:
            row = connection.execute(
                'SELECT platform, status, external_post_id, error_message, updated_at '
                'FROM post_social_publications WHERE post_token = ? AND platform = ?',
                (token, platform),
            ).fetchone()
        return dict(row) if row else None

    def claim_telegram_publication(self, token: str) -> str:
        """Share an idempotency lock between preview and Telegram bot actions."""
        with connect_database(self.path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            pending = connection.execute(
                "SELECT 1 FROM posts WHERE token = ? AND status = 'pending'", (token,),
            ).fetchone()
            if pending is None:
                return 'missing'
            row = connection.execute(
                'SELECT status, updated_at FROM post_telegram_publications WHERE post_token = ?',
                (token,),
            ).fetchone()
            if row and row['status'] == 'published':
                return 'published'
            if row and row['status'] == 'publishing':
                stale = connection.execute(
                    "SELECT ? < datetime('now', '-15 minutes')", (row['updated_at'],),
                ).fetchone()[0]
                if not stale:
                    return 'busy'
            connection.execute(
                "INSERT INTO post_telegram_publications "
                "(post_token, status, error_message, updated_at) "
                "VALUES (?, 'publishing', NULL, datetime('now')) "
                "ON CONFLICT(post_token) DO UPDATE SET status = 'publishing', "
                "error_message = NULL, updated_at = datetime('now')",
                (token,),
            )
            return 'claimed'

    def finish_telegram_publication(self, token: str, status: str,
                                   error: str | None = None) -> None:
        if status not in {'published', 'failed'}:
            raise ValueError('Invalid Telegram publication state')
        with connect_database(self.path) as connection:
            connection.execute(
                'UPDATE post_telegram_publications SET status = ?, error_message = ?, '
                "updated_at = datetime('now') WHERE post_token = ?",
                (status, (error or '')[:400] or None, token),
            )

    def get_telegram_publication(self, token: str) -> Optional[dict]:
        with connect_database(self.path) as connection:
            row = connection.execute(
                'SELECT status, error_message, updated_at FROM post_telegram_publications '
                'WHERE post_token = ?', (token,),
            ).fetchone()
        return dict(row) if row else None

    def cleanup(self) -> int:
        """Apply the post retention policy."""
        with connect_database(self.path) as connection:
            return cleanup_expired_posts(connection, self.ttl_hours)
