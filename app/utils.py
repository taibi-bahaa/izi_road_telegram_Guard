from __future__ import annotations

import html
import logging
import time
from typing import Any

from telegram import Chat, ChatMember, Update, User
from telegram.constants import ChatMemberStatus, ChatType
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import ContextTypes

from app.config import Settings
from app.db import Database


log = logging.getLogger(__name__)


def user_mention(user: User | None, user_id: int | None = None) -> str:
    if user is None:
        return f"<code>{user_id}</code>" if user_id is not None else "unknown user"
    name = html.escape(user.full_name or user.username or str(user.id))
    return f'<a href="tg://user?id={user.id}">{name}</a>'


def chat_label(chat: Chat) -> str:
    if chat.title:
        return html.escape(chat.title)
    if chat.username:
        return f"@{html.escape(chat.username)}"
    return str(chat.id)


def is_group_chat(chat: Chat) -> bool:
    return chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}


async def is_admin(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
    except TelegramError as exc:
        log.warning("Could not check admin status for user %s in chat %s: %s", user_id, chat_id, exc)
        return False
    return member.status in {
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    }


async def requester_is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not update.effective_chat or not update.effective_user:
        return False
    if update.effective_chat.type == ChatType.PRIVATE:
        return True
    return await is_admin(context, update.effective_chat.id, update.effective_user.id)


async def check_report_rate_limit(db: Database, settings: Settings, user_id: int) -> tuple[bool, int]:
    now = time.time()
    last = await db.get_last_report_time(user_id)
    if last is not None:
        wait = int(settings.report_rate_limit_seconds - (now - last))
        if wait > 0:
            return False, wait
    await db.set_last_report_time(user_id, now)
    return True, 0


async def send_admin_log(
    context: ContextTypes.DEFAULT_TYPE,
    settings: Settings,
    text: str,
    **kwargs: Any,
) -> None:
    if settings.admin_log_chat_id is None:
        return
    try:
        await context.bot.send_message(
            chat_id=settings.admin_log_chat_id,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
            **kwargs,
        )
    except (BadRequest, Forbidden) as exc:
        log.warning("Could not send admin log to %s: %s", settings.admin_log_chat_id, exc)
    except TelegramError:
        log.exception("Unexpected error while sending admin log")


def message_type(message: Any) -> str:
    if getattr(message, "text", None):
        return "text"
    if getattr(message, "photo", None):
        return "photo"
    if getattr(message, "video", None):
        return "video"
    if getattr(message, "document", None):
        return "document"
    if getattr(message, "animation", None):
        return "animation"
    if getattr(message, "sticker", None):
        return "sticker"
    if getattr(message, "voice", None):
        return "voice"
    if getattr(message, "audio", None):
        return "audio"
    if getattr(message, "poll", None):
        return "poll"
    return "other"


def member_can_be_moderated(member: ChatMember) -> bool:
    return member.status not in {
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    }
