# Contributing

Contributions, bug reports, and improvements are welcome!

## Local Verification

1. Create a virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Run syntax checks and tests:
   ```bash
   python -m py_compile app/*.py tests/*.py
   python -m unittest discover -s tests -p "*_test.py" -v
   ```

## Guidelines

- Never commit `.env`, Telegram bot tokens, chat IDs, or SQLite files under `data/`.
- Keep moderation actions fail-safe: missing Telegram permissions or already-deleted messages should log clear warnings rather than crashing.
- Add async tests in `tests/` for new moderation rules or commands.
