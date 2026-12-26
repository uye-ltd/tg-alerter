import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Final, Never, final

import structlog
from aiogram import Bot
from aiogram.exceptions import ClientDecodeError, TelegramRetryAfter
from aiogram.types import CallbackQuery, Update

from app.services.presses import Action, is_action

# Seconds that Telegram holds a request open while there are no presses.
POLL_TIMEOUT: Final[int] = 30
RETRY_DELAY: Final[float] = 5.0


def _last_update_id(content: str) -> int | None:
    """Find the update ID in a response that Aiogram could not decode."""
    try:
        return max(int(update["update_id"]) for update in json.loads(content)["result"])
    except ValueError, TypeError, KeyError, RecursionError:
        return None


@final
class UpdatePoller:
    """Receive button presses from one chat by long polling."""

    def __init__(
        self,
        bot: Bot,
        chat_id: int,
        press: Callable[[int, Action, str], Awaitable[str]],
        request_timeout: int,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._press = press
        self._request_timeout = request_timeout
        self._sleep = sleep
        self._offset: int | None = None

    async def run(self) -> Never:
        """Process presses until cancelled; failures are logged once per outage and retried."""
        failing = False
        while True:
            try:
                updates = await self._poll()
            except Exception as error:  # noqa: BLE001 - polling must outlive any failure
                if not failing:
                    # The error text may contain a URL with the token.
                    structlog.get_logger().warning("polling_failed", reason=type(error).__name__)
                failing = True
                retry_after = error.retry_after if isinstance(error, TelegramRetryAfter) else 0
                await self._sleep(max(RETRY_DELAY, retry_after))
                continue

            if failing:
                structlog.get_logger().info("polling_recovered")
            failing = False
            for update in updates:
                # Advance first, so that no update is processed forever.
                self._offset = update.update_id + 1
                if update.callback_query is not None:
                    await self._handle(update.callback_query)

    async def _poll(self) -> list[Update]:
        try:
            return await self._bot.get_updates(
                offset=self._offset,
                # A response with one update can be skipped alone when it does not decode.
                limit=1,
                timeout=POLL_TIMEOUT,
                allowed_updates=["callback_query"],
                request_timeout=POLL_TIMEOUT + self._request_timeout,
            )
        except ClientDecodeError as error:
            update_id = _last_update_id(error.data)
            if update_id is None:
                raise
            structlog.get_logger().warning("update_skipped", reason=type(error).__name__)
            self._offset = update_id + 1
            return []

    async def _handle(self, query: CallbackQuery) -> None:
        answer = None
        try:
            answer = await self._apply(query)
        except Exception as error:  # noqa: BLE001 - one bad press must not stop the others
            structlog.get_logger().warning("press_failed", reason=type(error).__name__)

        # Telegram refuses late answers; the press counts anyway.
        with suppress(Exception):
            await self._bot.answer_callback_query(
                query.id,
                text=answer,
                request_timeout=self._request_timeout,
            )

    async def _apply(self, query: CallbackQuery) -> str | None:
        """Apply a press from the alert chat; other presses get no explanation."""
        message, action = query.message, query.data
        if message is None or message.chat.id != self._chat_id or not is_action(action):
            return None
        answer = await self._press(message.message_id, action, query.from_user.full_name)
        structlog.get_logger().info("button_pressed", action=action)
        return answer
