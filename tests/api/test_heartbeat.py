import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import ClientSession
from pydantic import SecretStr

from app.config import Settings
from app.core.metrics import HEARTBEATS
from app.main import create_app
from tests.conftest import free_port
from tests.fakes import FakeMonitor, FakeTelegram, fake_monitor, fake_telegram


@pytest.fixture
async def telegram() -> AsyncIterator[FakeTelegram]:
    async with fake_telegram() as fake:
        yield fake


@pytest.fixture
async def monitor() -> AsyncIterator[FakeMonitor]:
    async with fake_monitor() as fake:
        yield fake


@asynccontextmanager
async def serving(settings: Settings, **update: object) -> AsyncIterator[ClientSession]:
    application = create_app(settings.model_copy(update=update))
    await application.start()
    try:
        secret = settings.webhook_secret.get_secret_value()
        async with ClientSession(
            f"http://127.0.0.1:{settings.http_port}",
            headers={"Authorization": f"Bearer {secret}"},
        ) as session:
            yield session
    finally:
        await application.stop()


async def beat(client: ClientSession, data: bytes = b"") -> tuple[int, dict[str, str]]:
    async with client.post("/heartbeat", data=data) as response:
        return response.status, await response.json()


def count(outcome: str) -> float:
    return float(HEARTBEATS.labels(outcome=outcome)._value.get())


async def test_heartbeat_pings_the_monitor_while_telegram_is_reachable(
    settings: Settings,
    telegram: FakeTelegram,
    monitor: FakeMonitor,
) -> None:
    before = count("ok")

    async with serving(
        settings,
        telegram_api_url=telegram.url,
        heartbeat_url=SecretStr(monitor.url),
    ) as client:
        # The body is not parsed.
        assert await beat(client, b"not json") == (200, {"status": "ok"})
        assert await beat(client) == (200, {"status": "ok"})

    assert monitor.pings == ["/ping/secret-check-id"] * 2
    assert [(method, data["chat_id"]) for method, data in telegram.calls] == [
        ("getChat", "-100123")
    ]
    assert count("ok") == before + 2


async def test_no_ping_while_the_bot_is_removed_from_the_chat(
    settings: Settings,
    telegram: FakeTelegram,
    monitor: FakeMonitor,
) -> None:
    before = count("telegram_unavailable")
    telegram.fail(403, "Forbidden: bot was kicked from the supergroup chat")

    async with serving(
        settings,
        telegram_api_url=telegram.url,
        heartbeat_url=SecretStr(monitor.url),
    ) as client:
        assert await beat(client) == (503, {"error": "telegram unavailable"})
        async with client.get("/ready") as response:
            assert response.status == 503

    assert monitor.pings == []
    assert count("telegram_unavailable") == before + 1


@pytest.mark.parametrize("status", [302, 404, 500])
async def test_unaccepted_pings_are_reported_without_following_redirects(
    capsys: pytest.CaptureFixture[str],
    settings: Settings,
    telegram: FakeTelegram,
    monitor: FakeMonitor,
    status: int,
) -> None:
    before = count("monitor_failed")
    monitor.status = status
    monitor.headers = {"Location": "/elsewhere"}

    async with serving(
        settings,
        telegram_api_url=telegram.url,
        heartbeat_url=SecretStr(monitor.url),
    ) as client:
        assert await beat(client) == (502, {"error": "monitor failed"})

    assert monitor.pings == ["/ping/secret-check-id"]
    assert f"HTTP {status}" in capsys.readouterr().out
    assert count("monitor_failed") == before + 1


@pytest.mark.parametrize("failing", [False, True], ids=["accepted", "refused"])
async def test_the_url_stays_out_of_the_logs_at_debug_level(
    capsys: pytest.CaptureFixture[str],
    settings: Settings,
    telegram: FakeTelegram,
    monitor: FakeMonitor,
    failing: bool,
) -> None:
    url = f"http://127.0.0.1:{free_port()}/ping/secret-check-id" if failing else monitor.url
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.NOTSET)

    async with serving(
        settings,
        telegram_api_url=telegram.url,
        heartbeat_url=SecretStr(url),
        log_level="DEBUG",
    ) as client:
        assert (await beat(client))[0] == (502 if failing else 200)

    output = capsys.readouterr()
    logs = output.out + output.err
    assert "application_started" in logs
    assert ("ConnectError" in logs) is failing
    assert "secret-check-id" not in logs
    # The fake Bot API shares the root logger, so only client records are checked.
    assert "httpx" not in logs
    assert "httpcore" not in logs


async def test_heartbeat_authenticates_before_anything_else(
    settings: Settings,
    telegram: FakeTelegram,
) -> None:
    async with serving(settings, telegram_api_url=telegram.url) as client:
        url = "/heartbeat"
        async with client.post(url, headers={"Authorization": "Bearer wrong"}) as response:
            assert response.status == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
        assert await beat(client) == (404, {"error": "heartbeat is not configured"})

    assert telegram.calls == []


async def test_oversized_heartbeats_are_rejected(
    settings: Settings,
    telegram: FakeTelegram,
    monitor: FakeMonitor,
) -> None:
    async with (
        serving(
            settings,
            telegram_api_url=telegram.url,
            heartbeat_url=SecretStr(monitor.url),
            max_body_bytes=10,
        ) as client,
        client.post("/heartbeat", data=b"x" * 11) as response,
    ):
        assert response.status == 413

    assert monitor.pings == []
