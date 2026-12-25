# Configuration

- `src/app/config/settings.py` defines Pydantic Settings loaded from `TG_ALERTER_*` environment variables and `.env`, with defaults in code.
- Secrets use `SecretStr` and have instructions in the README "Credentials" section.
- Every setting must appear in `.env.example`; a test enforces it.
- The docs configuration page is generated from `Settings`; edit field descriptions, not the page.
- Ruff `banned-api` bans `os.environ`, `os.getenv` and `os.putenv` outside `src/app/config/` and `tests/`.
