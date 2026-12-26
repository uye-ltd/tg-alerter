from collections.abc import Iterator
from pathlib import Path
from typing import Final, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX: Final[str] = "TG_ALERTER_"
MIN_SECRET_LENGTH: Final[int] = 16


def _is_http_url(value: str) -> bool:
    if not value.isprintable() or " " in value:
        return False
    try:
        url = urlsplit(value)
        _ = url.port  # Raises for a port that is not a number in range.
    except ValueError:
        return False
    return url.scheme in ("http", "https") and bool(url.hostname)


class Settings(BaseSettings):
    """Load application settings from the environment."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_nested_delimiter="__",
        extra="ignore",
        # Startup errors reach the logs, and rejected input can contain the token.
        hide_input_in_errors=True,
    )

    name: str = Field(default="tg-alerter", description="Telemetry service name")
    bot_token: SecretStr = Field(description="Telegram bot token from BotFather")
    chat_id: int = Field(description="Telegram chat that receives the alerts")
    message_thread_id: int | None = Field(
        default=None,
        description="Forum topic ID inside the chat",
    )
    webhook_secret: SecretStr = Field(
        description="Bearer secret that Grafana sends; at least 16 printable ASCII characters",
    )
    messages_secret: SecretStr | None = Field(
        default=None,
        description="Bearer secret of the services that post to POST /messages, unlike the webhook "
        "secret; the endpoint answers 404 when unset",
    )
    http_host: str = Field(default="127.0.0.1", description="Host of the HTTP server")
    http_port: int = Field(default=8000, ge=1, le=65535, description="Port of the HTTP server")
    max_body_bytes: int = Field(
        default=1_048_576, ge=1, description="Largest accepted webhook body"
    )
    telegram_api_url: str | None = Field(
        default=None,
        description="Bot API base URL; the official server when unset",
    )
    telegram_timeout: int = Field(default=10, gt=0, description="Seconds per Bot API request")
    max_retry_wait: float = Field(
        default=5.0,
        ge=0,
        description="Longest Telegram retry_after waited out inside a request",
    )
    remind_interval: float = Field(
        default=10_800.0,
        gt=0,
        description="Seconds after the last sound before a repeated notification reminds about a "
        "firing critical alert; must be shorter than the sender's repeat_interval",
    )
    heartbeat_url: SecretStr | None = Field(
        default=None,
        description="Secret http(s) URL of an external monitor that POST /heartbeat pings; "
        "the endpoint answers 404 when unset",
    )
    timezone: str = Field(
        default="UTC",
        description="IANA time zone of the button that mutes until 09:00",
    )
    state_path: Path | None = Field(
        default=None,
        description="SQLite file that keeps delivery state, including alert content, across "
        "restarts; state stays in memory when unset",
    )
    shutdown_grace_seconds: float = Field(
        default=15.0,
        gt=0,
        description="Seconds to wait for active requests during shutdown",
    )
    environment: Literal["development", "production", "test"] = Field(
        default="development",
        description="Deployment environment",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO",
        description="Root log level",
    )
    log_format: Literal["json", "console"] | None = Field(
        default=None,
        description="Log renderer; console in development and json otherwise",
    )
    otlp_endpoint: str | None = Field(
        default=None,
        description="OTLP/HTTP traces endpoint; tracing is off when unset",
    )
    readiness_timeout: float = Field(
        default=2.0,
        gt=0,
        description="Seconds allowed for the Telegram readiness check",
    )
    readiness_cache_ttl: float = Field(
        default=60.0,
        ge=0,
        description="Seconds to reuse the last readiness result",
    )

    @field_validator("webhook_secret", "messages_secret")
    @classmethod
    def validate_secret(cls, value: SecretStr | None, info: ValidationInfo) -> SecretStr | None:
        """Reject secrets that are short or cannot travel in an HTTP header."""
        if value is None:
            return None
        secret = value.get_secret_value()
        if len(secret) < MIN_SECRET_LENGTH or not all("!" <= char <= "~" for char in secret):
            name = f"{ENV_PREFIX}{str(info.field_name).upper()}"
            raise ValueError(f"{name} must be 16+ printable ASCII, no spaces")
        return value

    @field_validator("heartbeat_url")
    @classmethod
    def validate_heartbeat_url(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject values that are not http(s) URLs with a host, without repeating them."""
        if value is not None and not _is_http_url(value.get_secret_value()):
            raise ValueError("TG_ALERTER_HEARTBEAT_URL must be an http(s) URL with a host")
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Reject names that are missing from the time zone database."""
        try:
            ZoneInfo(value)
        except KeyError, ValueError, OSError:
            raise ValueError(
                "TG_ALERTER_TIMEZONE must be an IANA time zone name, such as Europe/Berlin"
            ) from None
        return value

    @model_validator(mode="after")
    def keep_secrets_apart(self) -> Self:
        """Reject one secret for both endpoints: a sender of messages must not fake alerts."""
        secret = self.messages_secret
        if secret is not None and secret.get_secret_value() == (
            self.webhook_secret.get_secret_value()
        ):
            raise ValueError("TG_ALERTER_MESSAGES_SECRET must differ from the webhook secret")
        return self

    @property
    def resolved_log_format(self) -> Literal["json", "console"]:
        """Select the explicit log format or the environment default."""
        if self.log_format is not None:
            return self.log_format
        return "console" if self.environment == "development" else "json"


def env_fields() -> Iterator[tuple[str, FieldInfo]]:
    """Yield every setting with its environment variable name."""
    for name, field in Settings.model_fields.items():
        yield f"{ENV_PREFIX}{name.upper()}", field


def load_settings() -> Settings:
    """Load environment and .env settings for one application instance."""
    return Settings()
