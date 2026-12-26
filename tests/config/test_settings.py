import re
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings, load_settings
from app.config.settings import env_fields

ENV_EXAMPLE: Final[Path] = Path(__file__).parents[2] / ".env.example"


def set_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TG_ALERTER_BOT_TOKEN", "42:TEST")
    monkeypatch.setenv("TG_ALERTER_CHAT_ID", "-100")
    monkeypatch.setenv("TG_ALERTER_WEBHOOK_SECRET", "0123456789abcdef")


def test_defaults_and_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required(monkeypatch)

    loaded = load_settings()

    assert loaded.http_port == 8000
    assert loaded.message_thread_id is None
    assert loaded.timezone == "UTC"
    assert loaded.remind_interval == 3 * 60 * 60
    assert loaded.resolved_log_format == "console"
    assert "42:TEST" not in repr(loaded)
    assert "0123456789abcdef" not in repr(loaded)


def test_process_environment_overrides_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required(monkeypatch)
    Path(".env").write_text("TG_ALERTER_NAME=From file\nTG_ALERTER_HTTP_PORT=9000\n")
    monkeypatch.setenv("TG_ALERTER_NAME", "From process")

    loaded = Settings()

    assert loaded.name == "From process"
    assert loaded.http_port == 9000


def test_explicit_log_format_and_production_default(settings: Settings) -> None:
    assert settings.resolved_log_format == "json"
    assert settings.model_copy(update={"log_format": "console"}).resolved_log_format == "console"


@pytest.mark.parametrize("secret", ["", "short", "with space 0123456789", "ключ-0123456789abc"])
def test_weak_webhook_secrets_are_rejected(secret: str) -> None:
    with pytest.raises(ValidationError, match="TG_ALERTER_WEBHOOK_SECRET"):
        Settings(bot_token=SecretStr("42:TEST"), chat_id=1, webhook_secret=SecretStr(secret))


@pytest.mark.parametrize("name", ["", "Mars/Olympus", "../etc/passwd", "America"])
def test_unknown_time_zones_are_rejected(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    set_required(monkeypatch)
    monkeypatch.setenv("TG_ALERTER_TIMEZONE", name)

    with pytest.raises(ValidationError, match="TG_ALERTER_TIMEZONE must be an IANA"):
        load_settings()


def test_time_zones_come_from_the_package_without_a_system_database() -> None:
    code = "import zoneinfo; zoneinfo.reset_tzpath(()); zoneinfo.ZoneInfo('Europe/Berlin')"

    subprocess.run([sys.executable, "-I", "-c", code], check=True)  # noqa: S603


@pytest.mark.parametrize(
    ("variable", "value"),
    [("TG_ALERTER_CHAT_ID", None), ("TG_ALERTER_WEBHOOK_SECRET", "hunter2")],
)
def test_validation_errors_hide_secrets(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    value: str | None,
) -> None:
    set_required(monkeypatch)
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError) as raised:
        load_settings()

    message = str(raised.value)
    assert variable.removeprefix("TG_ALERTER_").lower() in message
    assert not any(secret in message for secret in ("42:TEST", "0123456789abcdef", "hunter2"))


def test_every_setting_is_in_env_example_and_described() -> None:
    documented = set(
        re.findall(r"^#?\s*(TG_ALERTER_[A-Z0-9_]+)=", ENV_EXAMPLE.read_text(), re.MULTILINE)
    )

    fields = dict(env_fields())

    assert documented == set(fields)
    assert all(field.description for field in fields.values())


@pytest.mark.parametrize(
    "url",
    [
        "",
        "secret-check-id",
        "ftp://example.com/secret-check-id",
        "https:///secret-check-id",
        "https://[secret-check-id",
        "https://example.com:port/secret-check-id",
        "https://example.com/secret-check-id\n",
    ],
)
def test_unusable_heartbeat_urls_are_rejected_without_echoing_them(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    set_required(monkeypatch)
    monkeypatch.setenv("TG_ALERTER_HEARTBEAT_URL", url)

    with pytest.raises(ValidationError, match="TG_ALERTER_HEARTBEAT_URL must be") as raised:
        load_settings()

    assert "secret-check-id" not in str(raised.value)


def test_heartbeat_url_is_optional_and_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required(monkeypatch)
    assert load_settings().heartbeat_url is None

    monkeypatch.setenv("TG_ALERTER_HEARTBEAT_URL", "https://hc-ping.com/secret-check-id")
    loaded = load_settings()

    assert loaded.heartbeat_url is not None
    assert "secret-check-id" not in repr(loaded)


@pytest.mark.parametrize("secret", ["short", "test-secret-0123456789", "has a space 0123456789"])
def test_a_messages_secret_is_long_clean_and_its_own(
    monkeypatch: pytest.MonkeyPatch, secret: str
) -> None:
    monkeypatch.setenv("TG_ALERTER_BOT_TOKEN", "42:TEST")
    monkeypatch.setenv("TG_ALERTER_CHAT_ID", "-100")
    monkeypatch.setenv("TG_ALERTER_WEBHOOK_SECRET", "test-secret-0123456789")
    monkeypatch.setenv("TG_ALERTER_MESSAGES_SECRET", secret)

    with pytest.raises(ValidationError) as caught:
        load_settings()

    assert "TG_ALERTER_MESSAGES_SECRET" in str(caught.value)
    assert secret not in str(caught.value)
