import io
import json
import socket
from collections.abc import AsyncIterator

import pytest
from aiohttp import ClientSession
from pydantic import SecretStr

from app.config import Settings
from app.core.metrics import ALERTS_RECEIVED, TELEGRAM_MESSAGES
from app.main import AlerterApplication, create_app
from tests.fakes import FakeTelegram, fake_telegram, webhook


@pytest.fixture
async def telegram() -> AsyncIterator[FakeTelegram]:
    async with fake_telegram() as fake:
        yield fake


@pytest.fixture
async def application(
    settings: Settings,
    telegram: FakeTelegram,
) -> AsyncIterator[AlerterApplication]:
    app = create_app(settings.model_copy(update={"telegram_api_url": telegram.url}))
    await app.start()
    yield app
    await app.stop()


@pytest.fixture
async def client(application: AlerterApplication) -> AsyncIterator[ClientSession]:
    settings = application.settings
    secret = settings.webhook_secret.get_secret_value()
    async with ClientSession(
        f"http://127.0.0.1:{settings.http_port}",
        headers={"Authorization": f"Bearer {secret}"},
    ) as session:
        yield session


async def post(client: ClientSession, body: object) -> tuple[int, dict[str, str]]:
    async with client.post("/grafana", data=json.dumps(body)) as response:
        return response.status, await response.json()


async def test_firing_then_resolved_edits_one_message(
    client: ClientSession,
    telegram: FakeTelegram,
) -> None:
    received = ALERTS_RECEIVED.labels(status="firing")
    edited = TELEGRAM_MESSAGES.labels(outcome="edited")
    received_before, edited_before = received._value.get(), edited._value.get()

    assert await post(client, webhook()) == (200, {"status": "sent"})
    assert await post(client, webhook()) == (200, {"status": "unchanged"})
    assert await post(client, webhook("resolved")) == (200, {"status": "edited"})
    assert await post(client, webhook("resolved")) == (200, {"status": "unchanged"})

    assert [method for method, _ in telegram.calls] == ["sendMessage", "editMessageText"]
    sent, edit = (data for _, data in telegram.calls)
    assert sent["chat_id"] == "-100123"
    assert sent["parse_mode"] == "HTML"
    assert "&lt;free&gt; &amp; falling" in sent["text"]
    assert "Started: 2026-01-01 10:00:00 UTC" in sent["text"]
    assert edit["message_id"] == "1"
    assert "RESOLVED" in edit["text"]
    assert "<s>Disk is full</s>" in edit["text"]
    assert received._value.get() == received_before + 2
    assert edited._value.get() == edited_before + 1


@pytest.mark.parametrize("header", ["", "Bearer wrong", "Basic test-secret-0123456789"])
async def test_requests_without_the_secret_are_rejected(
    application: AlerterApplication,
    telegram: FakeTelegram,
    header: str,
) -> None:
    url = f"http://127.0.0.1:{application.settings.http_port}/grafana"

    async with (
        ClientSession() as session,
        session.post(url, json=webhook(), headers={"Authorization": header}) as response,
    ):
        assert response.status == 401

    assert telegram.calls == []


async def test_invalid_and_oversized_bodies_are_rejected(
    client: ClientSession,
    application: AlerterApplication,
    telegram: FakeTelegram,
) -> None:
    assert await post(client, {"status": "firing"}) == (400, {"error": "invalid payload"})
    async with client.post("/grafana", data="not json") as response:
        assert response.status == 400
    oversized = io.BytesIO(b"x" * (application.settings.max_body_bytes + 1))
    async with client.post("/grafana", data=oversized) as response:
        assert response.status == 413

    assert telegram.calls == []


async def test_telegram_failures_ask_grafana_to_retry(
    client: ClientSession,
    telegram: FakeTelegram,
) -> None:
    telegram.fail(500, "Internal Server Error")
    assert await post(client, webhook()) == (502, {"error": "delivery failed"})

    telegram.fail(429, "Too Many Requests", retry_after=60)
    async with client.post("/grafana", json=webhook()) as response:
        assert response.status == 503
        assert response.headers["Retry-After"] == "60"

    telegram.fail(400, "Bad Request: chat not found")
    assert (await post(client, webhook()))[0] == 502
    assert await post(client, webhook()) == (200, {"status": "sent"})


@pytest.mark.parametrize(
    ("status", "body"),
    [(502, "<html>Bad Gateway</html>"), (200, '{"ok": true, "result": {"text": "Disk is full"}}')],
)
async def test_undecodable_telegram_responses_are_failed_deliveries(
    caplog: pytest.LogCaptureFixture,
    client: ClientSession,
    telegram: FakeTelegram,
    status: int,
    body: str,
) -> None:
    failed = TELEGRAM_MESSAGES.labels(outcome="failed")
    failed_before = failed._value.get()
    telegram.respond_raw(status, body)

    assert await post(client, webhook()) == (502, {"error": "delivery failed"})

    assert failed._value.get() == failed_before + 1
    assert "delivery_failed" in caplog.text
    assert "Disk is full" not in caplog.text


async def test_operational_endpoints_cache_readiness(
    client: ClientSession,
    telegram: FakeTelegram,
) -> None:
    for _ in range(3):
        async with client.get("/ready") as response:
            assert response.status == 200
    async with client.get("/live") as response:
        assert await response.json() == {"status": "ok"}
    async with client.get("/metrics") as response:
        assert "tg_alerter_telegram_messages_total" in await response.text()

    assert [method for method, _ in telegram.calls] == ["getMe"]


async def test_rejected_token_affects_only_readiness(
    caplog: pytest.LogCaptureFixture,
    client: ClientSession,
    telegram: FakeTelegram,
) -> None:
    telegram.fail(401, "Unauthorized")

    async with client.get("/ready") as response:
        assert response.status == 503
    async with client.get("/live") as response:
        assert response.status == 200

    assert "readiness_failed" in caplog.text
    assert "TelegramUnauthorizedError" in caplog.text


async def test_failed_start_releases_resources(settings: Settings) -> None:
    broken = create_app(settings.model_copy(update={"http_host": "invalid host"}))

    with pytest.raises(socket.gaierror):
        await broken.start()


async def test_tracing_provider_is_shut_down(settings: Settings) -> None:
    traced = create_app(
        settings.model_copy(
            update={
                "otlp_endpoint": "http://127.0.0.1:4318/v1/traces",
                "bot_token": SecretStr("43:TEST"),
            }
        )
    )

    await traced.stop()
