from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import Any


log = logging.getLogger(__name__)


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._lock:
            with closing(self._connect()) as conn:
                conn.executescript(
                    """
                    PRAGMA journal_mode = WAL;
                    PRAGMA foreign_keys = ON;

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_id INTEGER NOT NULL,
                        message_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL,
                        message_type TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(chat_id, message_id)
                    );

                    CREATE INDEX IF NOT EXISTS idx_messages_user_chat
                        ON messages(chat_id, user_id, created_at DESC);

                    CREATE TABLE IF NOT EXISTS reports (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_id INTEGER NOT NULL,
                        target_message_id INTEGER NOT NULL,
                        target_user_id INTEGER NOT NULL,
                        reporter_user_id INTEGER NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(chat_id, target_message_id, reporter_user_id)
                    );

                    CREATE INDEX IF NOT EXISTS idx_reports_target
                        ON reports(chat_id, target_message_id);

                    CREATE TABLE IF NOT EXISTS moderation_actions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_id INTEGER NOT NULL,
                        target_user_id INTEGER NOT NULL,
                        target_message_id INTEGER,
                        action TEXT NOT NULL,
                        report_count INTEGER NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(chat_id, target_message_id, action)
                    );

                    CREATE UNIQUE INDEX IF NOT EXISTS idx_moderation_user_action
                        ON moderation_actions(chat_id, target_user_id, action)
                        WHERE target_message_id IS NULL;

                    CREATE TABLE IF NOT EXISTS report_rate_limits (
                        user_id INTEGER PRIMARY KEY,
                        last_report_at REAL NOT NULL
                    );
                    """
                )
                conn.commit()
        log.info("Database initialized at %s", self.path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    async def record_message(
        self,
        chat_id: int,
        message_id: int,
        user_id: int,
        message_type: str,
        max_per_user: int,
    ) -> None:
        async with self._lock:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO messages(chat_id, message_id, user_id, message_type)
                    VALUES (?, ?, ?, ?)
                    """,
                    (chat_id, message_id, user_id, message_type),
                )
                rows = conn.execute(
                    """
                    SELECT id FROM messages
                    WHERE chat_id = ? AND user_id = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT -1 OFFSET ?
                    """,
                    (chat_id, user_id, max_per_user),
                ).fetchall()
                stale_ids = [row["id"] for row in rows]
                if stale_ids:
                    placeholders = ",".join("?" for _ in stale_ids)
                    conn.execute(f"DELETE FROM messages WHERE id IN ({placeholders})", stale_ids)
                conn.commit()

    async def add_report(
        self,
        chat_id: int,
        target_message_id: int,
        target_user_id: int,
        reporter_user_id: int,
    ) -> bool:
        async with self._lock:
            with closing(self._connect()) as conn:
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO reports(
                        chat_id, target_message_id, target_user_id, reporter_user_id
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (chat_id, target_message_id, target_user_id, reporter_user_id),
                )
                conn.commit()
                return cursor.rowcount > 0

    async def count_message_reports(self, chat_id: int, target_message_id: int) -> int:
        async with self._lock:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(DISTINCT reporter_user_id) AS total FROM reports
                    WHERE chat_id = ? AND target_message_id = ?
                    """,
                    (chat_id, target_message_id),
                ).fetchone()
                return int(row["total"])

    async def count_user_reporters(
        self,
        chat_id: int,
        target_user_id: int,
        window_minutes: int,
    ) -> int:
        window_minutes = max(1, int(window_minutes))
        async with self._lock:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(DISTINCT reporter_user_id) AS total FROM reports
                    WHERE chat_id = ?
                      AND target_user_id = ?
                      AND created_at >= datetime('now', ?)
                    """,
                    (chat_id, target_user_id, f"-{window_minutes} minutes"),
                ).fetchone()
                return int(row["total"])

    async def get_recent_messages_for_user(self, chat_id: int, user_id: int) -> list[int]:
        async with self._lock:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    """
                    SELECT message_id FROM messages
                    WHERE chat_id = ? AND user_id = ?
                    ORDER BY created_at DESC, id DESC
                    """,
                    (chat_id, user_id),
                ).fetchall()
                return [int(row["message_id"]) for row in rows]

    async def delete_messages(self, chat_id: int, message_ids: Iterable[int]) -> None:
        ids = list(dict.fromkeys(message_ids))
        if not ids:
            return

        async with self._lock:
            with closing(self._connect()) as conn:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"DELETE FROM messages WHERE chat_id = ? AND message_id IN ({placeholders})",
                    [chat_id, *ids],
                )
                conn.commit()

    async def has_action(
        self,
        chat_id: int,
        target_message_id: int | None,
        action: str,
    ) -> bool:
        async with self._lock:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    """
                    SELECT 1 FROM moderation_actions
                    WHERE chat_id = ? AND target_message_id IS ? AND action = ?
                    LIMIT 1
                    """,
                    (chat_id, target_message_id, action),
                ).fetchone()
                return row is not None

    async def record_action(
        self,
        chat_id: int,
        target_user_id: int,
        target_message_id: int | None,
        action: str,
        report_count: int,
    ) -> bool:
        async with self._lock:
            with closing(self._connect()) as conn:
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO moderation_actions(
                        chat_id, target_user_id, target_message_id, action, report_count
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (chat_id, target_user_id, target_message_id, action, report_count),
                )
                conn.commit()
                return cursor.rowcount > 0

    async def record_user_action(
        self,
        chat_id: int,
        target_user_id: int,
        action: str,
        report_count: int,
    ) -> bool:
        return await self.record_action(
            chat_id=chat_id,
            target_user_id=target_user_id,
            target_message_id=None,
            action=action,
            report_count=report_count,
        )

    async def get_last_report_time(self, user_id: int) -> float | None:
        async with self._lock:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    "SELECT last_report_at FROM report_rate_limits WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                return None if row is None else float(row["last_report_at"])

    async def set_last_report_time(self, user_id: int, timestamp: float) -> None:
        async with self._lock:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    INSERT INTO report_rate_limits(user_id, last_report_at)
                    VALUES (?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET last_report_at = excluded.last_report_at
                    """,
                    (user_id, timestamp),
                )
                conn.commit()

    async def stats(self) -> dict[str, Any]:
        async with self._lock:
            with closing(self._connect()) as conn:
                messages = conn.execute("SELECT COUNT(*) AS total FROM messages").fetchone()["total"]
                reports = conn.execute("SELECT COUNT(*) AS total FROM reports").fetchone()["total"]
                actions = conn.execute(
                    "SELECT action, COUNT(*) AS total FROM moderation_actions GROUP BY action"
                ).fetchall()
                chats = conn.execute("SELECT COUNT(DISTINCT chat_id) AS total FROM messages").fetchone()[
                    "total"
                ]
                return {
                    "stored_messages": int(messages),
                    "reports": int(reports),
                    "chats": int(chats),
                    "actions": {row["action"]: int(row["total"]) for row in actions},
                }
