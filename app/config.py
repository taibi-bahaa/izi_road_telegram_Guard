from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


log = logging.getLogger(__name__)


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("Invalid integer for %s=%r; using default %s", name, raw, default)
        return default


def _parse_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default

    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False

    log.warning("Invalid boolean for %s=%r; using default %s", name, raw, default)
    return default


def _parse_allowed_chat_ids() -> set[int]:
    raw = os.getenv("ALLOWED_CHAT_IDS", "").strip()
    if not raw:
        log.warning("ALLOWED_CHAT_IDS is empty. Bot will operate in any group it is added to.")
        return set()

    allowed_chat_ids: set[int] = set()
    for item in raw.split(","):
        value = item.strip()
        if not value:
            continue
        try:
            allowed_chat_ids.add(int(value))
        except ValueError as exc:
            raise RuntimeError(f"Invalid chat id in ALLOWED_CHAT_IDS: {value!r}") from exc
    return allowed_chat_ids


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_log_chat_id: int | None
    allowed_chat_ids: set[int] = field(default_factory=set)
    auto_leave_unauthorized_chats: bool = True
    report_delete_threshold: int = 2
    report_ban_threshold: int = 3
    report_window_minutes: int = 60
    mute_minutes: int = 10
    max_stored_messages_per_user: int = 50
    report_rate_limit_seconds: int = 30
    database_path: Path = Path("data/bot.sqlite3")

    def is_chat_allowed(self, chat_id: int) -> bool:
        return not self.allowed_chat_ids or chat_id in self.allowed_chat_ids

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()

        token = os.getenv("BOT_TOKEN", "").strip()
        if not token:
            raise RuntimeError("BOT_TOKEN is required. Set it in .env or the environment.")

        admin_log_chat_id = None
        raw_admin_log = os.getenv("ADMIN_LOG_CHAT_ID", "").strip()
        if raw_admin_log:
            try:
                admin_log_chat_id = int(raw_admin_log)
            except ValueError as exc:
                raise RuntimeError("ADMIN_LOG_CHAT_ID must be a Telegram chat id integer.") from exc

        return cls(
            bot_token=token,
            admin_log_chat_id=admin_log_chat_id,
            allowed_chat_ids=_parse_allowed_chat_ids(),
            auto_leave_unauthorized_chats=_parse_bool("AUTO_LEAVE_UNAUTHORIZED_CHATS", True),
            report_delete_threshold=_parse_int("REPORT_DELETE_THRESHOLD", 2),
            report_ban_threshold=_parse_int("REPORT_BAN_THRESHOLD", 3),
            report_window_minutes=_parse_int("REPORT_WINDOW_MINUTES", 60),
            mute_minutes=_parse_int("MUTE_MINUTES", 10),
            max_stored_messages_per_user=_parse_int("MAX_STORED_MESSAGES_PER_USER", 50),
            report_rate_limit_seconds=_parse_int("REPORT_RATE_LIMIT_SECONDS", 30),
            database_path=Path(os.getenv("DATABASE_PATH", "data/bot.sqlite3")),
        )
