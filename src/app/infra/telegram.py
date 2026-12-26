import asyncio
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
from aiogram.types import LinkPreviewOptions

from app.services.errors import DeliveryError, EditRejectedError

NO_PREVIEW: Final[LinkPreviewOptions] = LinkPreviewOptions(is_disabled=True)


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

    async def send(self, text: str) -> int:
        """Post a message and return its ID."""
        try:
            message = await self._call(
                lambda: self._bot.send_message(
                    chat_id=self._chat_id,
                    message_thread_id=self._message_thread_id,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    link_preview_options=NO_PREVIEW,
                    request_timeout=self._request_timeout,
                )
            )
        except TelegramBadRequest as error:
            raise DeliveryError(error.message) from None
        return message.message_id

    async def edit(self, message_id: int, text: str) -> None:
        """Replace the text of an earlier message."""
        try:
            await self._call(
                lambda: self._bot.edit_message_text(
                    chat_id=self._chat_id,
                    message_id=message_id,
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
        """Verify that the Bot API accepts the token."""
        await self._bot.get_me(request_timeout=self._request_timeout)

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
