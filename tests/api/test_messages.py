import json
from collections.abc import AsyncIterator

import pytest
from aiohttp import ClientSession
from pydantic import SecretStr

from app.config import Settings
from app.core.metrics import MESSAGES
from app.main import AlerterApplication, create_app
from tests.fakes import FakeTelegram, fake_telegram

SECRET = "messages-secret-0123456789"


@pytest.fixture
async def telegram() -> AsyncIterator[FakeTelegram]:
    async with fake_telegram() as fake:
        yield fake


@pytest.fixture
async def application(
    settings: Settings, telegram: FakeTelegram
) -> AsyncIterator[AlerterApplication]:
    app = create_app(
        settings.model_copy(
            update={"telegram_api_url": telegram.url, "messages_secret": SecretStr(SECRET)}
        )
    )
    await app.start()
    yield app
    await app.stop()


@pytest.fixture
async def client(application: AlerterApplication) -> AsyncIterator[ClientSession]:
    async with ClientSession(
        f"http://127.0.0.1:{application.settings.http_port}",
        headers={"Authorization": f"Bearer {SECRET}"},
    ) as session:
        yield session


async def post(client: ClientSession, body: object) -> tuple[int, str]:
    data = body if isinstance(body, bytes) else json.dumps(body)
    async with client.post("/messages", data=data) as response:
        return response.status, await response.text()


async def test_a_message_is_escaped_and_posted_once(
    client: ClientSession, telegram: FakeTelegram, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {
        "key": "a",
        "title": "Job <failed>",
        "text": "Spotify & co",
        "url": "https://app.example.com/jobs/1?a=1&b=2",
        "silent": True,
    }
    duplicates = MESSAGES.labels(outcome="duplicate")
    before = duplicates._value.get()

    assert await post(client, body) == (200, '{"status": "sent"}')
    assert await post(client, body) == (200, '{"status": "duplicate"}')

    assert [method for method, _ in telegram.calls] == ["sendMessage"]
    sent = telegram.calls[0][1]
    assert sent["text"] == (
        "<b>Job &lt;failed&gt;</b>\nSpotify &amp; co\n"
        '<a href="https://app.example.com/jobs/1?a=1&amp;b=2">Open</a>'
    )
    assert sent["disable_notification"] == "true"
    assert duplicates._value.get() == before + 1
    assert SECRET not in capsys.readouterr().out


async def test_a_title_alone_is_posted_with_sound(
    client: ClientSession, telegram: FakeTelegram
) -> None:
    assert (await post(client, {"key": "a", "title": "Hello"}))[0] == 200

    assert telegram.calls[0][1]["text"] == "<b>Hello</b>"
    assert telegram.calls[0][1]["disable_notification"] == "false"


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        {"title": "no key"},
        {"key": "a", "title": ""},
        {"key": "a", "title": "t" * 201},
        {"key": "a", "title": "t", "text": "x" * 2001},
        {"key": "a", "title": "bell\x07"},
        {"key": "a", "title": "t", "url": "http://app.example.com/"},
        {"key": "a", "title": "t", "url": "https:///no-host"},
        {"key": "a", "title": "t", "url": "https://user:pw@app.example.com/"},
        {"key": "a", "title": "t", "url": "https://app.example.com/a b"},
        {"key": "a", "title": "t", "silent": "yes"},
        {"key": "a", "title": "t", "chat_id": 1},
    ],
)
async def test_a_wrong_body_is_refused_for_good(
    client: ClientSession, telegram: FakeTelegram, body: object
) -> None:
    assert await post(client, body) == (400, '{"error": "invalid message"}')

    assert telegram.calls == []


async def test_a_large_body_is_refused(client: ClientSession, telegram: FakeTelegram) -> None:
    status, _ = await post(client, b" " * 20_000)

    assert status == 413
    assert telegram.calls == []


@pytest.mark.parametrize("header", ["", "Bearer test-secret-0123456789", f"Basic {SECRET}"])
async def test_only_the_messages_secret_opens_it(
    application: AlerterApplication, telegram: FakeTelegram, header: str
) -> None:
    url = f"http://127.0.0.1:{application.settings.http_port}/messages"

    async with (
        ClientSession() as session,
        session.post(
            url, json={"key": "a", "title": "t"}, headers={"Authorization": header}
        ) as response,
    ):
        assert response.status == 401

    assert telegram.calls == []


async def test_the_messages_secret_does_not_open_the_webhook(client: ClientSession) -> None:
    async with client.post("/grafana", json={}) as response:
        assert response.status == 401


async def test_a_failure_asks_to_try_later_and_the_key_stays_open(
    client: ClientSession, telegram: FakeTelegram
) -> None:
    body = {"key": "a", "title": "t"}
    telegram.fail(500, "Internal Server Error")
    telegram.fail(429, "Too Many Requests", retry_after=90)

    assert (await post(client, body))[0] == 502
    async with client.post("/messages", json=body) as response:
        assert response.status == 503
        assert response.headers["Retry-After"] == "90"
    assert await post(client, body) == (200, '{"status": "sent"}')


async def test_without_its_secret_there_is_no_route(
    settings: Settings, telegram: FakeTelegram
) -> None:
    app = create_app(settings.model_copy(update={"telegram_api_url": telegram.url}))
    await app.start()
    try:
        url = f"http://127.0.0.1:{settings.http_port}/messages"
        async with ClientSession() as session, session.post(url, json={}) as response:
            assert response.status == 404
    finally:
        await app.stop()
