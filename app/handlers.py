from __future__ import annotations

import logging

from telegram import Update
from telegram.constants import ChatMemberStatus, ChatType
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from app.config import Settings
from app.db import Database
from app.moderation import ModerationService
from app.utils import (
    check_report_rate_limit,
    is_group_chat,
    member_can_be_moderated,
    message_type,
    requester_is_admin,
    send_admin_log,
)


log = logging.getLogger(__name__)


class BotHandlers:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.moderation = ModerationService(db, settings)
        self._warned_unauthorized_chats: set[int] = set()

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        text = (
            "Hi. I help groups handle spam reports.\n\n"
            "Add me to a group, promote me as an admin, then reply to spam with /report. "
            "After enough unique reports, I can delete, mute, ban, and clean up recent stored messages.\n\n"
            "Use /help for commands and setup notes."
        )
        await update.message.reply_text(text)

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        text = (
            "Commands:\n"
            "/report - Reply to a suspicious message to report it.\n"
            "/stats - Admin-only moderation stats.\n"
            "/unban <user_id> - Admin-only unban in the current group.\n"
            "/health - Admin-only in groups, available in private chat.\n\n"
            "Rules:\n"
            "- Duplicate reports from the same person do not increase the count.\n"
            "- You cannot report yourself.\n"
            "- Admins and owners are protected from reports.\n"
            f"- {self.settings.report_delete_threshold} reports: delete + "
            f"{self.settings.mute_minutes} minute mute.\n"
            f"- {self.settings.report_ban_threshold} unique reporters against a user within "
            f"{self.settings.report_window_minutes} minutes: ban + recent message cleanup."
        )
        await update.message.reply_text(text)

    async def report(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.message
        reporter = update.effective_user
        chat = update.effective_chat
        if not message or not reporter or not chat:
            return

        if not is_group_chat(chat):
            await message.reply_text("Use /report in a group by replying to the spam message.")
            return
        if not await self._ensure_group_allowed(chat, context, message):
            return

        target_message = message.reply_to_message
        if target_message is None:
            await message.reply_text("Reply to the message you want to report, then send /report.")
            return

        target_user = target_message.from_user
        if target_user is None:
            await message.reply_text("I cannot report this message because it has no sender user.")
            return

        if target_user.id == reporter.id:
            await message.reply_text("You cannot report yourself.")
            return

        allowed, wait_seconds = await check_report_rate_limit(self.db, self.settings, reporter.id)
        if not allowed:
            await message.reply_text(f"Please wait {wait_seconds}s before sending another report.")
            return

        try:
            target_member = await context.bot.get_chat_member(chat.id, target_user.id)
        except TelegramError as exc:
            log.warning("Could not inspect reported user %s in chat %s: %s", target_user.id, chat.id, exc)
            await message.reply_text("I could not check that user's status. Please check my permissions.")
            return

        if not member_can_be_moderated(target_member):
            await message.reply_text("That user is an admin or owner, so I will not act on this report.")
            return

        inserted = await self.db.add_report(
            chat_id=chat.id,
            target_message_id=target_message.message_id,
            target_user_id=target_user.id,
            reporter_user_id=reporter.id,
        )
        message_report_count = await self.db.count_message_reports(chat.id, target_message.message_id)
        user_report_count = await self.db.count_user_reporters(
            chat.id,
            target_user.id,
            self.settings.report_window_minutes,
        )

        if not inserted:
            await message.reply_text(
                "You already reported this message. "
                f"Message reports: {message_report_count}/{self.settings.report_delete_threshold}. "
                f"User reports: {user_report_count}/{self.settings.report_ban_threshold}."
            )
            return

        log.info(
            "Report recorded in chat %s against message %s/user %s by reporter %s. "
            "Message reports=%s User reports=%s",
            chat.id,
            target_message.message_id,
            target_user.id,
            reporter.id,
            message_report_count,
            user_report_count,
        )

        actions = await self.moderation.apply_threshold_actions(
            context,
            target_message,
            target_user,
            message_report_count,
            user_report_count,
        )
        counts_text = (
            f"Message reports: {message_report_count}/{self.settings.report_delete_threshold}. "
            f"User reports: {user_report_count}/{self.settings.report_ban_threshold}."
        )
        if actions:
            await message.reply_text(f"Report recorded. {counts_text} Action taken: {'; '.join(actions)}.")
        else:
            await message.reply_text(f"Report recorded. {counts_text}")

    async def track_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        user = update.effective_user
        chat = update.effective_chat
        if not message or not user or not chat or not is_group_chat(chat):
            return
        if not await self._ensure_group_allowed(chat, context, message, warn_once=True):
            return

        await self.db.record_message(
            chat_id=chat.id,
            message_id=message.message_id,
            user_id=user.id,
            message_type=message_type(message),
            max_per_user=self.settings.max_stored_messages_per_user,
        )

    async def stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        if update.effective_chat and is_group_chat(update.effective_chat):
            if not await self._ensure_group_allowed(update.effective_chat, context, update.message):
                return
        if not await requester_is_admin(update, context):
            await update.message.reply_text("Only admins can use /stats.")
            return

        stats = await self.db.stats()
        actions = stats["actions"] or {}
        action_lines = ", ".join(f"{name}: {total}" for name, total in actions.items()) or "none"
        await update.message.reply_text(
            "Bot stats:\n"
            f"- Chats tracked: {stats['chats']}\n"
            f"- Stored recent messages: {stats['stored_messages']}\n"
            f"- Reports: {stats['reports']}\n"
            f"- Actions: {action_lines}"
        )

    async def unban(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.message
        chat = update.effective_chat
        if not message or not chat:
            return
        if not is_group_chat(chat):
            await message.reply_text("Use /unban inside the group where the user was banned.")
            return
        if not await self._ensure_group_allowed(chat, context, message):
            return
        if not await requester_is_admin(update, context):
            await message.reply_text("Only admins can use /unban.")
            return

        user_id = self._parse_user_id(context.args)
        if user_id is None:
            await message.reply_text("Usage: /unban <user_id>")
            return

        if await self.moderation.unban_user(context, chat.id, user_id):
            await message.reply_text(f"Unbanned user {user_id}.")
            await send_admin_log(
                context,
                self.settings,
                f"<b>Manual unban</b>\n<b>Chat:</b> <code>{chat.id}</code>\n<b>User:</b> <code>{user_id}</code>",
            )
        else:
            await message.reply_text("I could not unban that user. Check my permissions and the user id.")

    async def health(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        if update.effective_chat and update.effective_chat.type != ChatType.PRIVATE:
            if is_group_chat(update.effective_chat):
                if not await self._ensure_group_allowed(update.effective_chat, context, update.message):
                    return
            if not await requester_is_admin(update, context):
                await update.message.reply_text("Only admins can use /health in groups.")
                return
        await update.message.reply_text("OK")

    async def error_handler(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.exception("Unhandled error while processing update %s", update, exc_info=context.error)

    async def my_chat_member(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        member_update = update.my_chat_member
        if member_update is None:
            return
        new_status = member_update.new_chat_member.status
        if is_group_chat(member_update.chat) and not self.settings.is_chat_allowed(member_update.chat.id):
            await self._reject_unauthorized_group(member_update.chat, context)
            return
        if new_status in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR}:
            log.info("Bot added/updated in chat %s as %s", member_update.chat.id, new_status)
        elif new_status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}:
            log.info("Bot removed from chat %s", member_update.chat.id)

    async def _ensure_group_allowed(
        self,
        chat: object,
        context: ContextTypes.DEFAULT_TYPE,
        message: object | None = None,
        warn_once: bool = False,
    ) -> bool:
        chat_id = getattr(chat, "id", None)
        if chat_id is None or self.settings.is_chat_allowed(chat_id):
            return True
        await self._reject_unauthorized_group(chat, context, message, warn_once=warn_once)
        return False

    async def _reject_unauthorized_group(
        self,
        chat: object,
        context: ContextTypes.DEFAULT_TYPE,
        message: object | None = None,
        warn_once: bool = False,
    ) -> None:
        chat_id = getattr(chat, "id", None)
        title = getattr(chat, "title", None) or getattr(chat, "username", None) or "unknown"
        log.warning("Unauthorized chat attempted to use bot: id=%s title=%r", chat_id, title)

        should_warn = chat_id is None or not warn_once or chat_id not in self._warned_unauthorized_chats
        if should_warn:
            warning = "This bot is private and is not enabled for this group."
            try:
                if message is not None and hasattr(message, "reply_text"):
                    await message.reply_text(warning)
                elif chat_id is not None:
                    await context.bot.send_message(chat_id=chat_id, text=warning)
            except TelegramError as exc:
                log.warning("Could not warn unauthorized chat %s: %s", chat_id, exc)
            finally:
                if chat_id is not None:
                    self._warned_unauthorized_chats.add(chat_id)

        if self.settings.auto_leave_unauthorized_chats and chat_id is not None:
            try:
                await context.bot.leave_chat(chat_id)
            except TelegramError as exc:
                log.warning("Could not leave unauthorized chat %s: %s", chat_id, exc)

    @staticmethod
    def _parse_user_id(args: list[str] | tuple[str, ...] | None) -> int | None:
        if not args:
            return None
        try:
            return int(args[0])
        except ValueError:
            return None
