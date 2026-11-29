"""Fast FIFO queue for posts received during the current Ghosted run.

The queue intentionally lives only in RAM.  A process restart discards
unfinished jobs; Telegram monitoring can then resume without SQLite work in
the update handler.
"""

import asyncio
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class QueuedPost:
    """One received post, kept until it is processed or the app stops."""

    chat_id: int
    group_key: str
    channel_username: str
    messages: list[Any]
    chat: Any
    attempts: int = 0
    delivered_user_ids: set[int] = field(default_factory=set)


class FifoPostQueue:
    """An in-memory, first-in-first-out queue with session deduplication."""

    MAX_SEEN_KEYS = 10_000

    def __init__(self) -> None:
        self._items: asyncio.Queue[QueuedPost] = asyncio.Queue()
        # Telegram can replay an update while reconnecting.  Keep its key for
        # this process lifetime so a replay cannot send a duplicate post.
        self._seen_keys: set[tuple[int, str]] = set()
        self._seen_order: deque[tuple[int, str]] = deque()

    def enqueue(
        self, chat_id: int, group_key: str, channel_username: str,
        messages: list[Any], chat: Any,
    ) -> bool:
        key = (chat_id, group_key)
        if key in self._seen_keys:
            return False
        self._seen_keys.add(key)
        self._seen_order.append(key)
        if len(self._seen_order) > self.MAX_SEEN_KEYS:
            self._seen_keys.discard(self._seen_order.popleft())
        self._items.put_nowait(QueuedPost(
            chat_id=chat_id,
            group_key=group_key,
            channel_username=channel_username,
            messages=messages,
            chat=chat,
        ))
        return True

    async def get(self) -> QueuedPost:
        return await self._items.get()

    def requeue(self, job: QueuedPost) -> None:
        """Put a temporarily failed job at the end of the FIFO queue."""
        self._items.put_nowait(job)

    def task_done(self) -> None:
        self._items.task_done()

    def pending_count(self) -> int:
        return self._items.qsize()
