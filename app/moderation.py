from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from telegram import ChatPermissions, Message, User
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import ContextTypes

from app.config import Settings
from app.db import Database
from app.utils import chat_label, send_admin_log, user_mention


log = logging.getLogger(__name__)


class ModerationService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    async def apply_threshold_actions(
        self,
        context: ContextTypes.DEFAULT_TYPE,
        message: Message,
        target_user: User,
        message_report_count: int,
        user_report_count: int,
    ) -> list[str]:
        actions: list[str] = []
        chat = message.chat
        chat_id = chat.id
        target_message_id = message.message_id

        if message_report_count >= self.settings.report_delete_threshold:
            recorded = await self.db.record_action(
                chat_id,
                target_user.id,
                target_message_id,
                "delete_and_mute",
                message_report_count,
            )
            if recorded:
                deleted = await self.delete_message(context, chat_id, target_message_id)
                muted = await self.mute_user(context, chat_id, target_user.id)
                action_bits = []
                if deleted:
                    action_bits.append("deleted reported message")
                if muted:
                    action_bits.append(f"muted for {self.settings.mute_minutes} minutes")
                if action_bits:
                    actions.append(", ".join(action_bits))
                await self.log_action(
                    context,
                    chat_label=chat_label(chat),
                    chat_id=chat_id,
                    target_user=target_user,
                    target_message_id=target_message_id,
                    action="Delete + temporary mute",
                    report_count=message_report_count,
                    report_label="Message reports",
                )

        if user_report_count >= self.settings.report_ban_threshold:
            recorded = await self.db.record_user_action(
                chat_id,
                target_user.id,
                "ban",
                user_report_count,
            )
            if recorded:
                deleted_count = await self.delete_recent_messages(context, chat_id, target_user.id)
                banned = await self.ban_user(context, chat_id, target_user.id)
                action_bits = []
                if banned:
                    action_bits.append("banned user")
                if deleted_count:
                    action_bits.append(f"deleted {deleted_count} stored recent message(s)")
                if action_bits:
                    actions.append(", ".join(action_bits))
                await self.log_action(
                    context,
                    chat_label=chat_label(chat),
                    chat_id=chat_id,
                    target_user=target_user,
                    target_message_id=target_message_id,
                    action="Ban + recent message cleanup",
                    report_count=user_report_count,
                    report_label="User reports",
                    extra=f"Deleted stored recent messages: {deleted_count}",
                )

        return actions

    async def delete_message(self, context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int) -> bool:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
            await self.db.delete_messages(chat_id, [message_id])
            return True
        except (BadRequest, Forbidden) as exc:
            log.warning("Could not delete message %s in chat %s: %s", message_id, chat_id, exc)
            return False
        except TelegramError:
            log.exception("Unexpected error deleting message %s in chat %s", message_id, chat_id)
            return False

    async def mute_user(self, context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
        until_date = datetime.now(UTC) + timedelta(minutes=self.settings.mute_minutes)
        permissions = ChatPermissions(
            can_send_messages=False,
            can_send_audios=False,
            can_send_documents=False,
            can_send_photos=False,
            can_send_videos=False,
            can_send_video_notes=False,
            can_send_voice_notes=False,
            can_send_polls=False,
            can_send_other_messages=False,
            can_add_web_page_previews=False,
            can_change_info=False,
            can_invite_users=False,
            can_pin_messages=False,
            can_manage_topics=False,
        )
        try:
            await context.bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                permissions=permissions,
                until_date=until_date,
            )
            return True
        except (BadRequest, Forbidden) as exc:
            log.warning("Could not mute user %s in chat %s: %s", user_id, chat_id, exc)
            return False
        except TelegramError:
            log.exception("Unexpected error muting user %s in chat %s", user_id, chat_id)
            return False

    async def ban_user(self, context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
        try:
            await context.bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
            return True
        except (BadRequest, Forbidden) as exc:
            log.warning("Could not ban user %s in chat %s: %s", user_id, chat_id, exc)
            return False
        except TelegramError:
            log.exception("Unexpected error banning user %s in chat %s", user_id, chat_id)
            return False

    async def unban_user(self, context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
        try:
            await context.bot.unban_chat_member(chat_id=chat_id, user_id=user_id, only_if_banned=True)
            return True
        except (BadRequest, Forbidden) as exc:
            log.warning("Could not unban user %s in chat %s: %s", user_id, chat_id, exc)
            return False
        except TelegramError:
            log.exception("Unexpected error unbanning user %s in chat %s", user_id, chat_id)
            return False

    async def delete_recent_messages(
        self,
        context: ContextTypes.DEFAULT_TYPE,
        chat_id: int,
        user_id: int,
    ) -> int:
        message_ids = await self.db.get_recent_messages_for_user(chat_id, user_id)
        deleted: list[int] = []
        failed: list[int] = []
        for message_id in message_ids:
            try:
                was_deleted = await self.delete_message(context, chat_id, message_id)
            except Exception:
                log.exception(
                    "Unexpected error while deleting recent message %s for user %s in chat %s",
                    message_id,
                    user_id,
                    chat_id,
                )
                failed.append(message_id)
                continue

            if was_deleted:
                deleted.append(message_id)
            else:
                failed.append(message_id)
        await self.db.delete_messages(chat_id, deleted)
        if failed:
            log.warning(
                "Failed to delete recent message IDs for user %s in chat %s: %s",
                user_id,
                chat_id,
                failed,
            )
        return len(deleted)

    async def log_action(
        self,
        context: ContextTypes.DEFAULT_TYPE,
        chat_label: str,
        chat_id: int,
        target_user: User,
        target_message_id: int | None,
        action: str,
        report_count: int,
        report_label: str = "Reports",
        extra: str | None = None,
    ) -> None:
        lines = [
            "<b>Moderation action</b>",
            f"<b>Action:</b> {action}",
            f"<b>Chat:</b> {chat_label} <code>{chat_id}</code>",
            f"<b>User:</b> {user_mention(target_user)} <code>{target_user.id}</code>",
            f"<b>{report_label}:</b> {report_count}",
        ]
        if target_message_id is not None:
            lines.append(f"<b>Message ID:</b> <code>{target_message_id}</code>")
        if extra:
            lines.append(html_escape_line(extra))
        await send_admin_log(context, self.settings, "\n".join(lines))


def html_escape_line(text: str) -> str:
    import html

    return html.escape(text)
