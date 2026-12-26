import json

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import ClientDecodeError, TelegramBadRequest

from app.infra.telegram import TelegramGateway
from app.services.errors import DeliveryError, EditRejectedError
from tests.fakes import FakeTelegram, fake_telegram


def gateway(telegram: FakeTelegram) -> tuple[TelegramGateway, Bot]:
    bot = Bot("42:TEST", session=AiohttpSession(api=TelegramAPIServer.from_base(telegram.url)))
    return TelegramGateway(bot, -1, 7, request_timeout=5, max_retry_wait=1), bot


async def test_short_flood_limit_is_waited_out_once() -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            telegram.fail(429, "Too Many Requests", retry_after=1)
            assert await client.send("hi", silent=False) == 2
            assert telegram.calls[-1][1]["message_thread_id"] == "7"

            telegram.fail(429, "Too Many Requests", retry_after=1)
            telegram.fail(429, "Too Many Requests", retry_after=1)
            with pytest.raises(DeliveryError) as raised:
                await client.send("hi", silent=False)
            assert raised.value.retry_after == 1


async def test_silent_replies_survive_a_deleted_original() -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            await client.send("first", silent=False)
            await client.send("reply", silent=True, reply_to=1)

    first, reply = (data for _, data in telegram.calls)
    assert first["disable_notification"] == "false"
    assert "reply_parameters" not in first
    assert reply["disable_notification"] == "true"
    parameters = json.loads(reply["reply_parameters"])
    assert parameters["message_id"] == 1
    assert parameters["allow_sending_without_reply"] is True


async def test_buttons_follow_the_message_and_carry_only_the_action() -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            await client.send("new", silent=True, buttons=True)
            await client.edit(1, "changed", buttons=True)
            await client.edit(1, "resolved", buttons=False)
            await client.send("reply", silent=True, reply_to=1)

    sent, changed, *plain = (data for _, data in telegram.calls)
    rows = json.loads(sent["reply_markup"])["inline_keyboard"]
    assert [(button["text"], button["callback_data"]) for row in rows for button in row] == [
        ("Take it", "ack"),
        ("Mute 1h", "mute:1h"),
        ("Mute till 09:00", "mute:morning"),
    ]
    assert changed["reply_markup"] == sent["reply_markup"]
    assert all("reply_markup" not in data for data in plain)


async def test_edit_errors_are_classified() -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            telegram.fail(400, "Bad Request: message is not modified")
            await client.edit(1, "same", buttons=False)

            telegram.fail(400, "Bad Request: message to edit not found")
            with pytest.raises(EditRejectedError):
                await client.edit(1, "new", buttons=False)

            telegram.fail(403, "Forbidden: bot was kicked")
            with pytest.raises(DeliveryError, match="TelegramForbiddenError"):
                await client.edit(1, "new", buttons=False)


@pytest.mark.parametrize(
    ("status", "body"),
    [(502, "<html>Bad Gateway</html>"), (200, '{"ok": true, "result": {"text": "alert"}}')],
)
async def test_undecodable_responses_are_delivery_errors(status: int, body: str) -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            telegram.respond_raw(status, body)
            with pytest.raises(DeliveryError, match=r"^ClientDecodeError$"):
                await client.send("hi", silent=False)


@pytest.mark.parametrize(
    "body",
    [
        '{"ok": true, "result": {"id": -1, "type": "supergroup"}}',
        '{"ok": true, "result": {"changed": "shape"}}',
    ],
)
async def test_check_accepts_a_success_that_does_not_decode(body: str) -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            await client.check()
            telegram.respond_raw(200, body)
            await client.check()

    assert [method for method, _ in telegram.calls] == ["getChat", "getChat"]


@pytest.mark.parametrize("body", ["<html>Bad Gateway</html>", '{"ok": false, "result": {}}', "[]"])
async def test_check_rejects_an_answer_without_success(body: str) -> None:
    async with fake_telegram() as telegram:
        client, bot = gateway(telegram)
        async with bot.session:
            telegram.respond_raw(200, body)
            with pytest.raises(ClientDecodeError):
                await client.check()

            telegram.fail(400, "Bad Request: chat not found")
            with pytest.raises(TelegramBadRequest):
                await client.check()
