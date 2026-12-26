import logging
import os
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import structlog
from pydantic import SecretStr

from app.config import Settings


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep developer settings and the local .env file out of tests."""
    for name in list(os.environ):
        if name.startswith("TG_ALERTER_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    """Restore global logging after each application test."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    config = structlog.get_config()
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers = handlers
    root.setLevel(level)  # Unlike assigning .level, this clears cached isEnabledFor results.
    structlog.configure(**config)


@pytest.fixture
def settings() -> Settings:
    """Create isolated settings with dummy credentials."""
    return Settings(
        environment="test",
        bot_token=SecretStr("42:TEST"),
        chat_id=-100123,
        webhook_secret=SecretStr("test-secret-0123456789"),
        # Nothing listens here, so an application without a fake finds Telegram down.
        telegram_api_url=f"http://127.0.0.1:{free_port()}",
        http_port=free_port(),
    )


def free_port() -> int:
    """Reserve an unused local port for a test server."""
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])
