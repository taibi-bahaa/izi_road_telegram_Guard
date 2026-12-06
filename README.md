# Telegram Community Moderation Bot

[![CI](https://github.com/taibi-bahaa/izi_road_telegram_Guard/actions/workflows/ci.yml/badge.svg)](https://github.com/taibi-bahaa/izi_road_telegram_Guard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](Dockerfile)

Production-ready community moderation bot for Telegram groups built with async `python-telegram-bot`, SQLite, Docker, and environment-based configuration.

> **Demo video coming soon** — once recorded, a walkthrough of `/report` thresholds, auto-mute/ban cleanup, and group allowlisting will be linked here.

## Features

- `/start` private intro.
- `/help` command usage.
- `/report` as a reply to a message.
- Unique reports per reporter and target message.
- Duplicate report protection.
- Self-report protection.
- Admin and owner protection.
- Optional approved-group allowlist.
- Rate-limited reports.
- Threshold actions:
  - 1 report: record only.
  - 2 reports by default: delete reported message and mute sender for 10 minutes.
  - 3 unique reporters against the same user within 60 minutes by default: ban sender and delete their recent stored messages.
- Recent message tracking per user and chat.
- Admin log chat notifications when `ADMIN_LOG_CHAT_ID` is configured.
- Admin-only `/stats`, `/unban`, and group `/health`.

## BotFather setup

1. Open Telegram and message [@BotFather](https://t.me/BotFather).
2. Run `/newbot`.
3. Choose a bot name and username.
4. Copy the bot token into `.env` as `BOT_TOKEN`.
5. Recommended for message cleanup: run `/setprivacy`, choose your bot, and disable privacy mode so the bot can see and store recent group messages.
6. Optional but recommended: run `/setcommands` in BotFather and add:

```text
start - Explain the bot
help - Show moderation commands
report - Report a message by replying to it
stats - Admin-only bot stats
unban - Admin-only unban by user id
health - Health check
```

The app also sets these commands on startup.

## Required group admin permissions

Add the bot to your group or supergroup, then promote it to admin with:

- Delete messages
- Ban users
- Restrict members

Without these permissions, the bot will still record reports but will log clear warnings when it cannot delete, mute, ban, or unban.

## Configuration

Copy the example environment file:

```bash
cp .env.example .env
```

Edit `.env`:

```env
BOT_TOKEN=123456:replace_me
ADMIN_LOG_CHAT_ID=
ALLOWED_CHAT_IDS=
AUTO_LEAVE_UNAUTHORIZED_CHATS=true
REPORT_DELETE_THRESHOLD=2
REPORT_BAN_THRESHOLD=3
REPORT_WINDOW_MINUTES=60
MUTE_MINUTES=10
MAX_STORED_MESSAGES_PER_USER=50
REPORT_RATE_LIMIT_SECONDS=30
DATABASE_PATH=data/bot.sqlite3
```

`ADMIN_LOG_CHAT_ID` is optional. To use it, create a private admin log group/channel, add the bot, and set the chat id. Group and channel ids are usually negative numbers.

`ALLOWED_CHAT_IDS` is optional but recommended for deployment. Set it to a comma-separated list of approved group ids:

```env
ALLOWED_CHAT_IDS=-1001234567890,-1009876543210
```

When `ALLOWED_CHAT_IDS` is empty, the bot allows all groups and logs this startup warning:

```text
ALLOWED_CHAT_IDS is empty. Bot will operate in any group it is added to.
```

When `ALLOWED_CHAT_IDS` is configured, unlisted groups cannot use `/report`, `/stats`, `/unban`, or group `/health`, and their messages are not tracked. If `AUTO_LEAVE_UNAUTHORIZED_CHATS=true`, the bot sends a short warning and leaves unauthorized groups.

`REPORT_DELETE_THRESHOLD` is counted per specific message. `REPORT_BAN_THRESHOLD` is counted per target user in the same chat across the rolling `REPORT_WINDOW_MINUTES` window, with each reporter counted once per target user during that window.

## Local run

Python 3.11+ is required.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m app.main
```

On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m app.main
```

## Docker run

```bash
docker compose up --build -d
docker compose logs -f
```

SQLite data is persisted in `./data` through the Compose volume mount.

## Usage

In a group, reply to spam with:

```text
/report
```

The bot will:

1. Check the replied message sender.
2. Refuse self-reports.
3. Refuse reports against admins and the owner.
4. Rate-limit the reporter.
5. Record one report per reporter per target message.
6. Reply with both the message-level and user-level report counts.
7. Apply message deletion/mute thresholds per message, and ban thresholds per target user over the rolling report window.

Admin commands:

```text
/stats
/unban <user_id>
/health
```

## Notes

- Telegram only allows bots to delete messages that are still deletable under Telegram's platform rules.
- Recent cleanup only applies to messages the bot has seen and stored since it joined or started. Disable BotFather privacy mode for the best results.
- Long polling is used for simplicity. Stop any webhook configured for the same bot token before running this bot.

## Running Tests

```bash
python -m unittest discover -s tests -p "*_test.py" -v
```

## License

[MIT](LICENSE) © 2026 Bahaa Taibi
