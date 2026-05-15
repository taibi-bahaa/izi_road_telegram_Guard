from __future__ import annotations

import logging

from telegram import BotCommand
from telegram.ext import (
    Application,
    ChatMemberHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from app.config import Settings
from app.db import Database
from app.handlers import BotHandlers


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def setup_bot(application: Application, db: Database) -> None:
    await db.initialize()
    commands = [
        BotCommand("start", "Explain the bot"),
        BotCommand("help", "Show moderation commands"),
        BotCommand("report", "Report a message by replying to it"),
        BotCommand("stats", "Admin-only bot stats"),
        BotCommand("unban", "Admin-only unban by user id"),
        BotCommand("health", "Health check"),
    ]
    await application.bot.set_my_commands(commands)


def build_application(settings: Settings, db: Database) -> Application:
    handlers = BotHandlers(db, settings)

    async def post_init(application: Application) -> None:
        await setup_bot(application, db)

    application = (
        Application.builder()
        .token(settings.bot_token)
        .post_init(post_init)
        .build()
    )

    application.add_handler(CommandHandler("start", handlers.start))
    application.add_handler(CommandHandler("help", handlers.help))
    application.add_handler(CommandHandler("report", handlers.report))
    application.add_handler(CommandHandler("stats", handlers.stats))
    application.add_handler(CommandHandler("unban", handlers.unban))
    application.add_handler(CommandHandler("health", handlers.health))
    application.add_handler(ChatMemberHandler(handlers.my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
    application.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.COMMAND, handlers.track_message))
    application.add_error_handler(handlers.error_handler)
    return application


def main() -> None:
    configure_logging()
    settings = Settings.from_env()
    db = Database(settings.database_path)

    application = build_application(settings, db)
    application.run_polling(allowed_updates=UpdateTypes.ALL)


class UpdateTypes:
    ALL = ["message", "my_chat_member"]


if __name__ == "__main__":
    main()
