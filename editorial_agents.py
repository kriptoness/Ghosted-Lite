"""Durable editorial queue and the two-agent handoff.

The first agent only selects and publishes.  The marketer owns policy and all
messages to the owner.  Candidate rows survive process restarts.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


MOSCOW = ZoneInfo('Europe/Moscow')
DEFAULT_POLICY = (
    'Канал о прикладном искусственном интеллекте. Подходят новые модели, '
    'продукты, заметные обновления и конкретные возможности ИИ. '
    'Не подходят исследования о животных и лабораторные курьёзы без '
    'практического применения. Сенсационность не заменяет соответствие формату. '
    'Не придумывай факты и отличай разные события от повторов одного события.'
)


class EditorialStore:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS editorial_settings (
                    name TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS editorial_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_channel TEXT NOT NULL, source_group TEXT NOT NULL,
                    message_ids TEXT NOT NULL, raw_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    event_key TEXT, score INTEGER, reason TEXT,
                    preview_token TEXT, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source_channel, source_group)
                );
                CREATE INDEX IF NOT EXISTS editorial_candidates_queue
                    ON editorial_candidates(status, created_at);
                CREATE TABLE IF NOT EXISTS editorial_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL, detail TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS marketer_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL, created_at TEXT NOT NULL,
                    sent_at TEXT
                );
                CREATE TABLE IF NOT EXISTS marketer_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    progress TEXT NOT NULL DEFAULT '',
                    last_result TEXT NOT NULL DEFAULT '',
                    owner_notes TEXT NOT NULL DEFAULT '',
                    last_action TEXT NOT NULL DEFAULT '',
                    next_run_at TEXT NOT NULL,
                    last_run_at TEXT,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    consecutive_errors INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS marketer_tasks_due
                    ON marketer_tasks(status, next_run_at);
            ''')
            db.execute("INSERT OR IGNORE INTO editorial_settings VALUES ('daily_target', '12')")
            db.execute('INSERT OR IGNORE INTO editorial_settings VALUES (?, ?)', ('policy', DEFAULT_POLICY))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def setting(self, name: str) -> str:
        with self.connect() as db:
            row = db.execute('SELECT value FROM editorial_settings WHERE name=?', (name,)).fetchone()
            return row['value'] if row else ''

    def set_setting(self, name: str, value: str) -> None:
        if name not in {'daily_target', 'policy', 'last_slot', 'quota_pause_until',
                        'marketing_goal', 'marketing_budget_rub', 'last_report_date'}:
            raise ValueError('Неизвестная настройка редактора')
        with self.connect() as db:
            db.execute('INSERT INTO editorial_settings(name,value) VALUES (?,?) '
                       'ON CONFLICT(name) DO UPDATE SET value=excluded.value', (name, value))

    def capture(self, channel: str, group: str, ids: list[int], text: str) -> bool:
        now = datetime.now(MOSCOW).isoformat()
        with self.connect() as db:
            cur = db.execute('INSERT OR IGNORE INTO editorial_candidates '
                '(source_channel,source_group,message_ids,raw_text,created_at,updated_at) '
                'VALUES (?,?,?,?,?,?)', (channel, group, json.dumps(ids), text, now, now))
            return cur.rowcount > 0

    def candidates(self, limit: int = 20) -> list[dict]:
        cutoff = (datetime.now(MOSCOW) - timedelta(days=3)).isoformat()
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM editorial_candidates WHERE status='pending' AND created_at>=? "
                'ORDER BY created_at ASC LIMIT ?', (cutoff, limit))]

    def pending_count(self) -> int:
        cutoff = (datetime.now(MOSCOW) - timedelta(days=3)).isoformat()
        with self.connect() as db:
            return db.execute(
                "SELECT COUNT(*) FROM editorial_candidates "
                "WHERE status='pending' AND created_at>=?", (cutoff,),
            ).fetchone()[0]

    def selected(self) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM editorial_candidates WHERE status='selected' "
                             'ORDER BY updated_at LIMIT 1').fetchone()
            return dict(row) if row else None

    def published_events(self) -> list[str]:
        cutoff = (datetime.now(MOSCOW) - timedelta(days=3)).isoformat()
        with self.connect() as db:
            return [row['event_key'] for row in db.execute(
                "SELECT event_key FROM editorial_candidates WHERE status='published' "
                'AND event_key IS NOT NULL AND created_at>=?', (cutoff,))]

    def update(self, candidate_id: int, status: str, **fields) -> None:
        allowed = {'event_key', 'score', 'reason', 'preview_token'}
        if any(key not in allowed for key in fields):
            raise ValueError('Неизвестное поле кандидата')
        fields.update(status=status, updated_at=datetime.now(MOSCOW).isoformat())
        assignments = ', '.join(f'{key}=?' for key in fields)
        with self.connect() as db:
            db.execute(f'UPDATE editorial_candidates SET {assignments} WHERE id=?',
                       (*fields.values(), candidate_id))

    def event(self, kind: str, detail: str) -> None:
        with self.connect() as db:
            db.execute('INSERT INTO editorial_events(kind,detail,created_at) VALUES (?,?,?)',
                       (kind, detail[:2000], datetime.now(MOSCOW).isoformat()))

    def enqueue_notice(self, text: str) -> None:
        with self.connect() as db:
            db.execute('INSERT INTO marketer_outbox(text,created_at) VALUES (?,?)',
                       (text[:3500], datetime.now(MOSCOW).isoformat()))

    def pending_notices(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                'SELECT id,text FROM marketer_outbox WHERE sent_at IS NULL ORDER BY id LIMIT 20')]

    def mark_notice_sent(self, notice_id: int) -> None:
        with self.connect() as db:
            db.execute('UPDATE marketer_outbox SET sent_at=? WHERE id=?',
                       (datetime.now(MOSCOW).isoformat(), notice_id))

    def create_marketer_task(self, goal: str) -> tuple[int, bool]:
        """Persist a long-running goal and avoid duplicate active goals."""
        goal = ' '.join(goal.split())[:1000]
        if len(goal) < 5:
            raise ValueError('Опишите задачу минимум пятью символами.')
        now = datetime.now(MOSCOW).isoformat()
        with self.connect() as db:
            existing = db.execute(
                "SELECT id FROM marketer_tasks WHERE lower(goal)=lower(?) "
                "AND status IN ('active','waiting_input','waiting_approval') "
                'ORDER BY id DESC LIMIT 1', (goal,),
            ).fetchone()
            if existing:
                return int(existing['id']), False
            cur = db.execute(
                'INSERT INTO marketer_tasks(goal,status,next_run_at,created_at,updated_at) '
                "VALUES (?,'active',?,?,?)", (goal, now, now, now),
            )
            return int(cur.lastrowid), True

    def marketer_task(self, task_id: int) -> dict | None:
        with self.connect() as db:
            row = db.execute('SELECT * FROM marketer_tasks WHERE id=?', (task_id,)).fetchone()
            return dict(row) if row else None

    def marketer_tasks(self, limit: int = 10) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM marketer_tasks ORDER BY "
                "CASE status WHEN 'active' THEN 0 WHEN 'waiting_input' THEN 1 "
                "WHEN 'waiting_approval' THEN 2 ELSE 3 END, updated_at DESC LIMIT ?",
                (max(1, min(50, int(limit))),),
            )
            return [dict(row) for row in rows]

    def due_marketer_task(self) -> dict | None:
        now = datetime.now(MOSCOW).isoformat()
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM marketer_tasks WHERE status='active' AND next_run_at<=? "
                'ORDER BY next_run_at,id LIMIT 1', (now,),
            ).fetchone()
            return dict(row) if row else None

    def append_marketer_task_note(self, task_id: int, note: str, run_now: bool = True) -> bool:
        note = ' '.join(note.split())[:1500]
        if not note:
            return False
        now = datetime.now(MOSCOW).isoformat()
        with self.connect() as db:
            row = db.execute('SELECT owner_notes FROM marketer_tasks WHERE id=?', (task_id,)).fetchone()
            if not row:
                return False
            notes = '\n'.join(part for part in (row['owner_notes'], note) if part)[-4000:]
            if run_now:
                cur = db.execute(
                    "UPDATE marketer_tasks SET owner_notes=?,status='active',next_run_at=?,updated_at=? "
                    'WHERE id=?', (notes, now, now, task_id),
                )
            else:
                cur = db.execute(
                    'UPDATE marketer_tasks SET owner_notes=?,updated_at=? WHERE id=?',
                    (notes, now, task_id),
                )
            return cur.rowcount > 0

    def set_marketer_task_status(self, task_id: int, status: str, run_now: bool = False) -> bool:
        allowed = {'active', 'paused', 'waiting_input', 'waiting_approval', 'completed', 'cancelled'}
        if status not in allowed:
            raise ValueError('Неизвестный статус задачи AI-маркетолога.')
        now = datetime.now(MOSCOW).isoformat()
        with self.connect() as db:
            if run_now and status == 'active':
                cur = db.execute(
                    'UPDATE marketer_tasks SET status=?,next_run_at=?,updated_at=? WHERE id=?',
                    (status, now, now, task_id),
                )
            else:
                cur = db.execute(
                    'UPDATE marketer_tasks SET status=?,updated_at=? WHERE id=?',
                    (status, now, task_id),
                )
            return cur.rowcount > 0

    def finish_marketer_task_cycle(
        self, task_id: int, *, status: str, progress: str, last_result: str,
        last_action: str, next_run_at: str, error: bool = False,
    ) -> int:
        """Atomically save one worker turn, retry time, and consecutive failures."""
        allowed = {'active', 'waiting_input', 'waiting_approval', 'completed'}
        if status not in allowed:
            raise ValueError('Недопустимый итоговый статус задачи AI-маркетолога.')
        now = datetime.now(MOSCOW).isoformat()
        with self.connect() as db:
            row = db.execute(
                'SELECT consecutive_errors FROM marketer_tasks WHERE id=?', (task_id,),
            ).fetchone()
            if not row:
                return 0
            errors = int(row['consecutive_errors']) + 1 if error else 0
            final_status = 'failed' if errors >= 5 else status
            db.execute(
                'UPDATE marketer_tasks SET status=?,progress=?,last_result=?,last_action=?,'
                'next_run_at=?,last_run_at=?,updated_at=?,run_count=run_count+1,'
                'consecutive_errors=? WHERE id=?',
                (final_status, progress[:2000], last_result[:5000], last_action[:80],
                 next_run_at, now, now, errors, task_id),
            )
            return errors

    def recent_events(self, limit: int = 10) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                'SELECT kind,detail,created_at FROM editorial_events ORDER BY id DESC LIMIT ?', (limit,))]

    def recent_candidates(self, limit: int = 20) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                'SELECT source_channel,message_ids,raw_text,status,score,reason,created_at '
                'FROM editorial_candidates ORDER BY id DESC LIMIT ?', (limit,))
            result = []
            for row in rows:
                ids = json.loads(row['message_ids'])
                result.append({
                    'channel': row['source_channel'], 'text': row['raw_text'][:200],
                    'source': f'https://t.me/{row["source_channel"].lstrip("@")}/{ids[0]}' if ids else '',
                    'status': row['status'], 'score': row['score'],
                    'reason': row['reason'], 'created_at': row['created_at'],
                })
            return result

    def candidate_page(self, page: int, limit: int = 15) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                'SELECT source_channel,message_ids,raw_text,status,reason '
                'FROM editorial_candidates ORDER BY id DESC LIMIT ? OFFSET ?',
                (limit, (page - 1) * limit),
            )
            return [dict(row) for row in rows]

    def published_today(self) -> int:
        today = datetime.now(MOSCOW).date().isoformat()
        with self.connect() as db:
            try:
                # Count the Telegram delivery timestamp, even if optional card
                # generation completes after midnight and the candidate remains selected.
                published = db.execute(
                    "SELECT p.updated_at FROM editorial_candidates c "
                    "JOIN post_telegram_publications p ON p.post_token=c.preview_token "
                    "WHERE c.status IN ('selected','published','blocked') "
                    "AND p.status='published' "
                ).fetchall()
                count = 0
                for row in published:
                    timestamp = datetime.fromisoformat(row['updated_at'])
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=timezone.utc)
                    if timestamp.astimezone(MOSCOW).date().isoformat() == today:
                        count += 1
                return count
            except sqlite3.OperationalError as error:
                if 'no such table: post_telegram_publications' not in str(error):
                    raise
                # EditorialStore is also used alone in offline tests and tools.
                return db.execute(
                    "SELECT COUNT(*) FROM editorial_candidates "
                    "WHERE status='published' AND substr(updated_at,1,10)=?", (today,),
                ).fetchone()[0]

    def expire(self) -> list[str]:
        cutoff = (datetime.now(MOSCOW) - timedelta(days=3)).isoformat()
        with self.connect() as db:
            channels = [row['source_channel'] for row in db.execute(
                "SELECT source_channel FROM editorial_candidates WHERE status='pending' AND created_at<?",
                (cutoff,))]
            db.execute("UPDATE editorial_candidates SET status='expired' "
                       "WHERE status='pending' AND created_at<?", (cutoff,))
            db.execute("DELETE FROM editorial_candidates WHERE status IN "
                       "('expired','rejected','duplicate','published') AND created_at<?", (cutoff,))
            return channels

    def due_slot(self) -> str | None:
        now = datetime.now(MOSCOW)
        minute = now.hour * 60 + now.minute
        if minute < 7 * 60 or minute >= 24 * 60:
            return None
        target = max(1, min(40, int(self.setting('daily_target'))))
        interval = 17 * 60 / target
        slot = int((minute - 7 * 60 + interval / 2) / interval) - 1
        if slot < 0:
            return None
        key = f'{now.date().isoformat()}:{slot}'
        return key if self.setting('last_slot') != key else None


def decode_editorial_response(raw: str, offered: set[int]) -> list[dict]:
    """Treat model output as untrusted data; invalid batches stay pending."""
    raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip())
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError('Groq не вернул список кандидатов')
    result = []
    for item in data:
        if not isinstance(item, dict) or item.get('id') not in offered:
            continue
        result.append({
            'id': item['id'], 'fit': item.get('fit') is True,
            'score': max(0, min(100, int(item.get('score', 0)))),
            'event_key': str(item.get('event_key', '')).strip().lower()[:160],
            'reason': str(item.get('reason', ''))[:300],
        })
    if {item['id'] for item in result} != offered:
        raise ValueError('Groq оценил не все посты')
    return result
