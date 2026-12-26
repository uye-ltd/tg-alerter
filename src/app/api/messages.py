import hmac
import math
from typing import Final
from urllib.parse import urlsplit

import structlog
from aiohttp import web
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from app.core.metrics import MESSAGES
from app.services.errors import DeliveryError
from app.services.messages import Note, NoteRelay

# Far above what the field limits allow, and far below the limit of the alert webhook.
MAX_MESSAGE_BYTES: Final[int] = 16_384
# Control characters other than a line break and a tab.
PLAIN_TEXT: Final[str] = r"^[^\x00-\x08\x0b-\x1f\x7f]*$"

RELAY: Final[web.AppKey[NoteRelay]] = web.AppKey("note_relay", NoteRelay)
SECRET: Final[web.AppKey[SecretStr]] = web.AppKey("messages_secret", SecretStr)


class Message(BaseModel):
    """Body of `POST /messages`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(min_length=1, max_length=128, pattern=PLAIN_TEXT)
    title: str = Field(min_length=1, max_length=200, pattern=PLAIN_TEXT)
    text: str = Field(default="", max_length=2000, pattern=PLAIN_TEXT)
    url: str = Field(default="", max_length=500)
    silent: bool = False

    @field_validator("url")
    @classmethod
    def https_only(cls, value: str) -> str:
        """Accept an absolute https URL with a host and no credentials."""
        if not value:
            return value
        url = urlsplit(value)
        printable = value.isascii() and value.isprintable() and " " not in value
        if not (printable and url.scheme == "https" and url.hostname) or "@" in url.netloc:
            raise ValueError("url must be an https URL")
        return value

    def to_note(self) -> Note:
        """Convert to the service type."""
        return Note(self.key, self.title, self.text, self.url, self.silent)


def _error(status: int, message: str, **headers: str) -> web.Response:
    return web.json_response({"error": message}, status=status, headers=headers)


async def post_message(request: web.Request) -> web.Response:
    """Post one message of another service.

    4xx other than 401 and 429 means that this body will never be accepted; 429, 502 and 503
    mean that it can be sent again later with the same key.
    """
    secret = request.app[SECRET].get_secret_value()
    header = request.headers.get("Authorization", "")
    if not hmac.compare_digest(
        header.encode("utf-8", errors="surrogateescape"),
        f"Bearer {secret}".encode(),
    ):
        return _error(401, "unauthorized", **{"WWW-Authenticate": "Bearer"})

    body = await request.clone(client_max_size=MAX_MESSAGE_BYTES).read()
    try:
        message = Message.model_validate_json(body)
    except ValidationError as error:
        MESSAGES.labels(outcome="rejected").inc()
        # Only the kinds: field names and values are the sender's content.
        kinds = sorted({item["type"] for item in error.errors(include_input=False)})
        structlog.get_logger().warning("message_rejected", errors=kinds[:5])
        return _error(400, "invalid message")

    try:
        posting = await request.app[RELAY].post(message.to_note())
    except DeliveryError as error:
        MESSAGES.labels(outcome="failed").inc()
        structlog.get_logger().warning(
            "message_failed", reason=str(error), retry_after=error.retry_after
        )
        if error.retry_after is None:
            return _error(502, "delivery failed")
        return _error(503, "rate limited", **{"Retry-After": str(math.ceil(error.retry_after))})

    MESSAGES.labels(outcome=posting).inc()
    structlog.get_logger().info("message_done", result=posting)
    return web.json_response({"status": posting})


def add_message_route(app: web.Application, relay: NoteRelay, secret: SecretStr) -> None:
    """Serve `POST /messages` behind its own secret."""
    app[RELAY] = relay
    app[SECRET] = secret
    app.router.add_post("/messages", post_message)
