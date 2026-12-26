import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Final, final

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramAPIError,
    TelegramBadRequest,
    TelegramRetryAfter,
)
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    ReplyParameters,
)

from app.services.errors import DeliveryError, EditRejectedError
from app.services.presses import Action

NO_PREVIEW: Final[LinkPreviewOptions] = LinkPreviewOptions(is_disabled=True)


def _button(text: str, action: Action) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=action)


BUTTONS: Final[InlineKeyboardMarkup] = InlineKeyboardMarkup(
    inline_keyboard=[
        [_button("Take it", "ack")],
        [_button("Mute 1h", "mute:1h"), _button("Mute till 09:00", "mute:morning")],
    ]
)


def _succeeded(content: str) -> bool:
    """Tell whether a response that Aiogram could not decode reports success."""
    try:
        return json.loads(content)["ok"] is True
    except ValueError, TypeError, KeyError, RecursionError:
        return False


@final
class TelegramGateway:
    """Deliver messages to one chat through the Bot API."""

    def __init__(
        self,
        bot: Bot,
        chat_id: int,
        message_thread_id: int | None,
        request_timeout: int,
        max_retry_wait: float,
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._message_thread_id = message_thread_id
        self._request_timeout = request_timeout
        self._max_retry_wait = max_retry_wait

    async def send(
        self,
        text: str,
        *,
        silent: bool,
        buttons: bool = False,
        reply_to: int | None = None,
    ) -> int:
        """Post a message, optionally with action buttons or as a reply, and return its ID."""
        reply_parameters = None
        if reply_to is not None:
            # A reply must arrive even when the original message was deleted.
            reply_parameters = ReplyParameters(
                message_id=reply_to,
                allow_sending_without_reply=True,
            )

        try:
            message = await self._call(
                lambda: self._bot.send_message(
                    chat_id=self._chat_id,
                    message_thread_id=self._message_thread_id,
                    reply_parameters=reply_parameters,
                    reply_markup=BUTTONS if buttons else None,
                    disable_notification=silent,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    link_preview_options=NO_PREVIEW,
                    request_timeout=self._request_timeout,
                )
            )
        except TelegramBadRequest as error:
            raise DeliveryError(error.message) from None
        return message.message_id

    async def edit(self, message_id: int, text: str, *, buttons: bool) -> None:
        """Replace the text of an earlier message and show or remove its buttons."""
        try:
            await self._call(
                lambda: self._bot.edit_message_text(
                    chat_id=self._chat_id,
                    message_id=message_id,
                    # Telegram removes the buttons when an edit omits them.
                    reply_markup=BUTTONS if buttons else None,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    link_preview_options=NO_PREVIEW,
                    request_timeout=self._request_timeout,
                )
            )
        except TelegramBadRequest as error:
            if "message is not modified" not in error.message:
                raise EditRejectedError(error.message) from None

    async def check(self) -> None:
        """Verify that the Bot API accepts the token and shows the chat to the bot."""
        try:
            await self._bot.get_chat(self._chat_id, request_timeout=self._request_timeout)
        except ClientDecodeError as error:
            # Only success matters here, not fields that a newer Bot API may have changed.
            if not _succeeded(error.data):
                raise

    async def _call[T](self, request: Callable[[], Awaitable[T]]) -> T:
        """Run a request, waiting out one short flood limit; errors carry no URL or content."""
        retried = False
        while True:
            try:
                return await request()
            except TelegramRetryAfter as error:
                if retried or error.retry_after > self._max_retry_wait:
                    raise DeliveryError("flood limit", error.retry_after) from None
                retried = True
                await asyncio.sleep(error.retry_after)
            except TelegramBadRequest:
                raise
            except (TelegramAPIError, ClientDecodeError) as error:
                raise DeliveryError(type(error).__name__) from None
