import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final, final

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from structlog.testing import capture_logs

from app.infra.updates import POLL_TIMEOUT, RETRY_DELAY, UpdatePoller
from tests.fakes import FakeTelegram, fake_telegram, press

CHAT: Final[int] = -100123


@final
class Desk:
    """A poller whose retries wait for the test."""

    def __init__(self, bot: Bot) -> None:
        self.pressed: list[tuple[int, str, str]] = []
        self.press_error: Exception | None = None
        self.delays: asyncio.Queue[float] = asyncio.Queue()
        self.retry = asyncio.Semaphore(0)
        self.poller = UpdatePoller(bot, CHAT, self.press, request_timeout=5, sleep=self.sleep)

    async def press(self, message_id: int, action: str, name: str) -> str:
        if self.press_error is not None:
            raise self.press_error
        self.pressed.append((message_id, action, name))
        return "Taken"

    async def sleep(self, delay: float) -> None:
        self.delays.put_nowait(delay)
        await self.retry.acquire()


@pytest.fixture
async def telegram() -> AsyncIterator[FakeTelegram]:
    async with fake_telegram() as fake:
        yield fake


@asynccontextmanager
async def polling(telegram: FakeTelegram) -> AsyncIterator[Desk]:
    session = AiohttpSession(api=TelegramAPIServer.from_base(telegram.url))
    async with Bot("42:TEST", session=session).context() as bot:
        desk = Desk(bot)
        task = asyncio.create_task(desk.poller.run())
        try:
            yield desk
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task


async def test_press_is_applied_answered_and_confirmed(telegram: FakeTelegram) -> None:
    with capture_logs() as logs:
        async with polling(telegram) as desk:
            telegram.push(press())
            answers = await telegram.wait_calls("answerCallbackQuery")
            await telegram.wait_polls(2)

    assert desk.pressed == [(1, "ack", "Ann <Lee>")]
    assert answers == [{"callback_query_id": "q1", "text": "Taken"}]
    first, second = telegram.polls
    assert json.loads(first["allowed_updates"]) == ["callback_query"]
    assert int(first["timeout"]) == POLL_TIMEOUT
    assert "offset" not in first
    assert second["offset"] == "101"
    assert logs == [{"event": "button_pressed", "log_level": "info", "action": "ack"}]


@pytest.mark.parametrize(
    "update",
    [
        press(chat_id=-5),
        press(message=None, inline_message_id="i"),
        press("mute:2h"),
        press(None, game_short_name="g"),
    ],
)
async def test_foreign_presses_are_answered_without_details(
    telegram: FakeTelegram,
    update: dict[str, object],
) -> None:
    async with polling(telegram) as desk:
        telegram.push(update)
        answers = await telegram.wait_calls("answerCallbackQuery")

    assert desk.pressed == []
    assert answers == [{"callback_query_id": "q1"}]


async def test_press_on_an_inaccessible_message_is_applied(telegram: FakeTelegram) -> None:
    message = {"message_id": 3, "date": 0, "chat": {"id": CHAT, "type": "supergroup"}}

    async with polling(telegram) as desk:
        telegram.push(press(message=message))
        await telegram.wait_calls("answerCallbackQuery")

    assert desk.pressed == [(3, "ack", "Ann <Lee>")]


async def test_outage_is_logged_once_and_polling_recovers(telegram: FakeTelegram) -> None:
    flood = {
        "ok": False,
        "error_code": 429,
        "description": "Too Many Requests",
        "parameters": {"retry_after": 60},
    }
    conflict = {"ok": False, "error_code": 409, "description": "Conflict"}
    telegram.fail_poll(502, "<html>Bad Gateway</html>")
    telegram.fail_poll(429, json.dumps(flood))
    telegram.fail_poll(409, json.dumps(conflict))
    telegram.push(press())

    delays = []
    with capture_logs() as logs:
        async with polling(telegram) as desk:
            for _ in range(3):
                delays.append(await desk.delays.get())
                desk.retry.release()
            await telegram.wait_calls("answerCallbackQuery")

    assert delays == [RETRY_DELAY, 60, RETRY_DELAY]
    assert len(desk.pressed) == 1
    assert logs == [
        {"event": "polling_failed", "log_level": "warning", "reason": "ClientDecodeError"},
        {"event": "polling_recovered", "log_level": "info"},
        {"event": "button_pressed", "log_level": "info", "action": "ack"},
    ]


async def test_undecodable_update_is_skipped_alone(telegram: FakeTelegram) -> None:
    telegram.push({"callback_query": {"id": "broken"}})
    telegram.push(press())

    with capture_logs() as logs:
        async with polling(telegram) as desk:
            await telegram.wait_polls(3)

    assert desk.delays.empty()
    assert len(desk.pressed) == 1
    assert [poll.get("offset") for poll in telegram.polls] == [None, "101", "102"]
    assert [log["event"] for log in logs] == ["update_skipped", "button_pressed"]


async def test_failed_press_and_refused_answer_do_not_stop_polling(telegram: FakeTelegram) -> None:
    with capture_logs() as logs:
        async with polling(telegram) as desk:
            desk.press_error = RuntimeError("Ann")
            telegram.push(press())
            assert await telegram.wait_calls("answerCallbackQuery") == [{"callback_query_id": "q1"}]
            await telegram.wait_polls(2)

            desk.press_error = None
            telegram.fail(400, "Bad Request: query is too old")
            telegram.push(press())
            await telegram.wait_polls(3)

    assert len(desk.pressed) == 1
    assert [log["event"] for log in logs] == ["press_failed", "button_pressed"]
    assert "Ann" not in str(logs)


async def test_other_updates_are_confirmed_and_ignored(telegram: FakeTelegram) -> None:
    async with polling(telegram):
        telegram.push({})
        await telegram.wait_polls(2)

    assert telegram.polls[1]["offset"] == "101"
    assert telegram.calls == []
