from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from telegram.constants import ChatMemberStatus, ChatType
from telegram.error import BadRequest

from app.config import Settings
from app.db import Database
from app.handlers import BotHandlers
from app.moderation import ModerationService


CHAT_ID = -100123
TARGET_USER_ID = 42


class FakeUser:
    def __init__(self, user_id: int, full_name: str = "User") -> None:
        self.id = user_id
        self.full_name = full_name
        self.username = None


class FakeChat:
    def __init__(
        self,
        chat_id: int = CHAT_ID,
        chat_type: str = ChatType.SUPERGROUP,
        title: str = "Smoke Test Chat",
    ) -> None:
        self.id = chat_id
        self.type = chat_type
        self.title = title
        self.username = None


class FakeMessage:
    def __init__(
        self,
        message_id: int,
        from_user: FakeUser,
        reply_to_message: "FakeMessage | None" = None,
        chat_id: int = CHAT_ID,
        chat_type: str = ChatType.SUPERGROUP,
    ) -> None:
        self.message_id = message_id
        self.chat = FakeChat(chat_id=chat_id, chat_type=chat_type)
        self.from_user = from_user
        self.reply_to_message = reply_to_message
        self.replies: list[str] = []

    async def reply_text(self, text: str) -> None:
        self.replies.append(text)


class FakeBot:
    def __init__(
        self,
        member_status: str = ChatMemberStatus.MEMBER,
        fail_delete_ids: set[int] | None = None,
    ) -> None:
        self.member_status = member_status
        self.fail_delete_ids = fail_delete_ids or set()
        self.deleted: list[tuple[int, int]] = []
        self.muted: list[tuple[int, int]] = []
        self.banned: list[tuple[int, int]] = []
        self.logs: list[str] = []
        self.left_chats: list[int] = []

    async def get_chat_member(self, chat_id: int, user_id: int) -> SimpleNamespace:
        return SimpleNamespace(status=self.member_status)

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        if message_id in self.fail_delete_ids:
            raise BadRequest("message to delete not found")
        self.deleted.append((chat_id, message_id))

    async def restrict_chat_member(self, chat_id: int, user_id: int, **kwargs: object) -> None:
        self.muted.append((chat_id, user_id))

    async def ban_chat_member(self, chat_id: int, user_id: int) -> None:
        self.banned.append((chat_id, user_id))

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> None:
        self.logs.append(text)

    async def leave_chat(self, chat_id: int) -> None:
        self.left_chats.append(chat_id)


class FakeContext:
    def __init__(self, bot: FakeBot) -> None:
        self.bot = bot
        self.args: list[str] = []


class FakeUpdate:
    def __init__(self, message: FakeMessage, reporter: FakeUser) -> None:
        self.message = message
        self.effective_message = message
        self.effective_user = reporter
        self.effective_chat = message.chat


def settings(
    db_path: Path,
    allowed_chat_ids: set[int] | None = None,
    auto_leave_unauthorized_chats: bool = True,
) -> Settings:
    return Settings(
        bot_token="123:ABC",
        admin_log_chat_id=None,
        allowed_chat_ids=allowed_chat_ids or set(),
        auto_leave_unauthorized_chats=auto_leave_unauthorized_chats,
        report_delete_threshold=2,
        report_ban_threshold=3,
        report_window_minutes=60,
        mute_minutes=10,
        max_stored_messages_per_user=50,
        report_rate_limit_seconds=0,
        database_path=db_path,
    )


class ModerationSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)
        self.tmp = TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "bot.sqlite3")
        await self.db.initialize()
        self.settings = settings(self.db.path)

    async def asyncTearDown(self) -> None:
        self.tmp.cleanup()

    async def test_empty_allowed_chat_ids_allows_all_groups(self) -> None:
        settings_obj = settings(self.db.path, allowed_chat_ids=set())
        self.assertTrue(settings_obj.is_chat_allowed(CHAT_ID))
        self.assertTrue(settings_obj.is_chat_allowed(CHAT_ID - 1))

        user = FakeUser(7, "Member")
        message = FakeMessage(50, user, chat_id=CHAT_ID - 1)
        handlers = BotHandlers(self.db, settings_obj)
        await handlers.track_message(FakeUpdate(message, user), FakeContext(FakeBot()))

        stored = await self.db.get_recent_messages_for_user(CHAT_ID - 1, user.id)
        self.assertEqual(stored, [50])

    async def test_non_empty_allowed_chat_ids_allows_listed_group(self) -> None:
        settings_obj = settings(self.db.path, allowed_chat_ids={CHAT_ID})
        self.assertTrue(settings_obj.is_chat_allowed(CHAT_ID))

        user = FakeUser(7, "Member")
        message = FakeMessage(50, user)
        handlers = BotHandlers(self.db, settings_obj)
        await handlers.track_message(FakeUpdate(message, user), FakeContext(FakeBot()))

        stored = await self.db.get_recent_messages_for_user(CHAT_ID, user.id)
        self.assertEqual(stored, [50])

    async def test_non_empty_allowed_chat_ids_blocks_unlisted_group(self) -> None:
        settings_obj = settings(self.db.path, allowed_chat_ids={CHAT_ID})
        self.assertFalse(settings_obj.is_chat_allowed(CHAT_ID - 1))

    async def test_two_message_reports_delete_and_mute(self) -> None:
        target = FakeUser(TARGET_USER_ID, "Target")
        message = FakeMessage(10, target)
        bot = FakeBot()
        context = FakeContext(bot)

        await self.db.add_report(CHAT_ID, 10, TARGET_USER_ID, 1)
        await self.db.add_report(CHAT_ID, 10, TARGET_USER_ID, 2)
        message_count = await self.db.count_message_reports(CHAT_ID, 10)
        user_count = await self.db.count_user_reporters(CHAT_ID, TARGET_USER_ID, 60)

        actions = await ModerationService(self.db, self.settings).apply_threshold_actions(
            context,
            message,
            target,
            message_count,
            user_count,
        )

        self.assertEqual(message_count, 2)
        self.assertEqual(user_count, 2)
        self.assertEqual(bot.deleted, [(CHAT_ID, 10)])
        self.assertEqual(bot.muted, [(CHAT_ID, TARGET_USER_ID)])
        self.assertFalse(bot.banned)
        self.assertTrue(any("muted" in action for action in actions))

    async def test_three_unique_reporters_across_messages_bans_once(self) -> None:
        target = FakeUser(TARGET_USER_ID, "Target")
        message = FakeMessage(11, target)
        bot = FakeBot()
        context = FakeContext(bot)

        for message_id in (10, 11, 12):
            await self.db.record_message(CHAT_ID, message_id, TARGET_USER_ID, "text", 50)

        await self.db.add_report(CHAT_ID, 10, TARGET_USER_ID, 1)
        await self.db.add_report(CHAT_ID, 10, TARGET_USER_ID, 2)
        await self.db.add_report(CHAT_ID, 11, TARGET_USER_ID, 3)

        message_count = await self.db.count_message_reports(CHAT_ID, 11)
        user_count = await self.db.count_user_reporters(CHAT_ID, TARGET_USER_ID, 60)
        service = ModerationService(self.db, self.settings)

        await service.apply_threshold_actions(context, message, target, message_count, user_count)
        await service.apply_threshold_actions(context, message, target, message_count, user_count)

        self.assertEqual(message_count, 1)
        self.assertEqual(user_count, 3)
        self.assertEqual(bot.banned, [(CHAT_ID, TARGET_USER_ID)])
        self.assertEqual(len(bot.deleted), 3)

    async def test_recent_message_cleanup_continues_after_delete_failure(self) -> None:
        for message_id in (10, 11, 12):
            await self.db.record_message(CHAT_ID, message_id, TARGET_USER_ID, "text", 50)

        bot = FakeBot(fail_delete_ids={11})
        context = FakeContext(bot)
        service = ModerationService(self.db, self.settings)

        with self.assertLogs("app.moderation", level="WARNING") as logs:
            deleted_count = await service.delete_recent_messages(context, CHAT_ID, TARGET_USER_ID)

        self.assertEqual(deleted_count, 2)
        self.assertEqual(bot.deleted, [(CHAT_ID, 12), (CHAT_ID, 10)])
        self.assertTrue(any("Failed to delete recent message IDs" in item for item in logs.output))
        self.assertTrue(any("11" in item for item in logs.output))

    async def test_unauthorized_group_messages_are_not_stored(self) -> None:
        unauthorized_chat_id = CHAT_ID - 1
        settings_obj = settings(self.db.path, allowed_chat_ids={CHAT_ID})
        user = FakeUser(7, "Member")
        message = FakeMessage(50, user, chat_id=unauthorized_chat_id)
        bot = FakeBot()
        handlers = BotHandlers(self.db, settings_obj)

        with self.assertLogs("app.handlers", level="WARNING") as logs:
            await handlers.track_message(FakeUpdate(message, user), FakeContext(bot))

        stored = await self.db.get_recent_messages_for_user(unauthorized_chat_id, user.id)
        self.assertEqual(stored, [])
        self.assertTrue(any(str(unauthorized_chat_id) in item for item in logs.output))
        self.assertEqual(
            message.replies,
            ["This bot is private and is not enabled for this group."],
        )
        self.assertEqual(bot.left_chats, [unauthorized_chat_id])

    async def test_unauthorized_group_report_is_rejected(self) -> None:
        unauthorized_chat_id = CHAT_ID - 1
        settings_obj = settings(self.db.path, allowed_chat_ids={CHAT_ID})
        target = FakeUser(TARGET_USER_ID, "Target")
        reporter = FakeUser(7, "Reporter")
        target_message = FakeMessage(10, target, chat_id=unauthorized_chat_id)
        command_message = FakeMessage(
            99,
            reporter,
            reply_to_message=target_message,
            chat_id=unauthorized_chat_id,
        )
        bot = FakeBot()
        handlers = BotHandlers(self.db, settings_obj)

        with self.assertLogs("app.handlers", level="WARNING") as logs:
            await handlers.report(FakeUpdate(command_message, reporter), FakeContext(bot))

        stats = await self.db.stats()
        self.assertEqual(stats["reports"], 0)
        self.assertTrue(any(str(unauthorized_chat_id) in item for item in logs.output))
        self.assertEqual(
            command_message.replies,
            ["This bot is private and is not enabled for this group."],
        )
        self.assertEqual(bot.left_chats, [unauthorized_chat_id])
        self.assertFalse(bot.deleted)
        self.assertFalse(bot.muted)
        self.assertFalse(bot.banned)

    async def test_same_reporter_counts_once_for_user_ban_threshold(self) -> None:
        await self.db.add_report(CHAT_ID, 10, TARGET_USER_ID, 1)
        await self.db.add_report(CHAT_ID, 11, TARGET_USER_ID, 1)
        await self.db.add_report(CHAT_ID, 11, TARGET_USER_ID, 2)

        message_count = await self.db.count_message_reports(CHAT_ID, 11)
        user_count = await self.db.count_user_reporters(CHAT_ID, TARGET_USER_ID, 60)

        self.assertEqual(message_count, 2)
        self.assertEqual(user_count, 2)

    async def test_report_response_shows_message_and_user_counts(self) -> None:
        target = FakeUser(TARGET_USER_ID, "Target")
        reporter = FakeUser(7, "Reporter")
        target_message = FakeMessage(10, target)
        command_message = FakeMessage(99, reporter, reply_to_message=target_message)
        context = FakeContext(FakeBot())

        handlers = BotHandlers(self.db, self.settings)
        await handlers.report(FakeUpdate(command_message, reporter), context)

        self.assertEqual(
            command_message.replies[-1],
            "Report recorded. Message reports: 1/2. User reports: 1/3.",
        )

    async def test_admin_target_is_not_reported_or_acted_on(self) -> None:
        target_admin = FakeUser(TARGET_USER_ID, "Admin")
        reporter = FakeUser(7, "Reporter")
        target_message = FakeMessage(10, target_admin)
        command_message = FakeMessage(99, reporter, reply_to_message=target_message)
        bot = FakeBot(member_status=ChatMemberStatus.ADMINISTRATOR)
        context = FakeContext(bot)

        handlers = BotHandlers(self.db, self.settings)
        await handlers.report(FakeUpdate(command_message, reporter), context)

        stats = await self.db.stats()
        self.assertEqual(stats["reports"], 0)
        self.assertFalse(bot.deleted)
        self.assertFalse(bot.muted)
        self.assertFalse(bot.banned)
        self.assertIn("admin or owner", command_message.replies[-1])


if __name__ == "__main__":
    unittest.main()
