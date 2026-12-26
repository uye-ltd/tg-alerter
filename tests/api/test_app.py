import io
import json
import socket
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp import ClientSession
from pydantic import SecretStr

from app.config import Settings
from app.core.metrics import ALERTS_RECEIVED, TELEGRAM_MESSAGES
from app.main import AlerterApplication, create_app
from tests.fakes import FakeTelegram, alertmanager_webhook, fake_telegram, press, webhook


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

    assert [method for method, _ in telegram.calls] == [
        "sendMessage",
        "editMessageText",
        "sendMessage",
    ]
    sent, edit, reply = (data for _, data in telegram.calls)
    assert sent["chat_id"] == "-100123"
    assert sent["parse_mode"] == "HTML"
    assert "&lt;free&gt; &amp; falling" in sent["text"]
    assert ">2026-01-01 10:00 UTC</tg-time>" in sent["text"]
    assert sent["disable_notification"] == "true"
    assert edit["message_id"] == "1"
    assert "✅ <s><b>DiskFull</b> — Disk is full</s>" in edit["text"]
    assert reply["text"] == "✅ Resolved after 14m"
    assert reply["disable_notification"] == "true"
    assert json.loads(reply["reply_parameters"])["message_id"] == 1
    assert received._value.get() == received_before + 2
    assert edited._value.get() == edited_before + 1


async def test_alertmanager_payload_is_delivered_with_a_reminder(
    settings: Settings,
    telegram: FakeTelegram,
) -> None:
    app = create_app(
        settings.model_copy(update={"telegram_api_url": telegram.url, "remind_interval": 1e-9})
    )
    reminded = TELEGRAM_MESSAGES.labels(outcome="reminded")
    reminded_before = reminded._value.get()
    await app.start()
    try:
        async with ClientSession(
            f"http://127.0.0.1:{settings.http_port}",
            headers={"Authorization": f"Bearer {settings.webhook_secret.get_secret_value()}"},
        ) as session:
            assert await post(session, alertmanager_webhook()) == (200, {"status": "sent"})
            assert await post(session, alertmanager_webhook()) == (200, {"status": "reminded"})
    finally:
        await app.stop()

    sent, reminder = (data for _, data in telegram.calls)
    assert sent["text"].startswith("🔴 <b>EndpointDown</b> — Probe cast is failing\n")
    assert sent["disable_notification"] == "false"
    assert "href" not in sent["text"]
    assert 'unix="1767268800"' in sent["text"]
    assert reminder["text"].startswith("🔴 Still firing: <b>EndpointDown</b>, since ")
    assert reminder["disable_notification"] == "false"
    assert reminded._value.get() == reminded_before + 1


async def test_unusable_end_times_do_not_reject_the_webhook(client: ClientSession) -> None:
    body = webhook("resolved")
    alerts = body["alerts"]
    assert isinstance(alerts, list)
    alerts[0]["endsAt"] = "not a time"

    assert await post(client, body) == (200, {"status": "sent"})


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

    assert [method for method, _ in telegram.calls] == ["getChat"]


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


async def test_delivery_state_survives_an_application_restart(
    settings: Settings,
    telegram: FakeTelegram,
    tmp_path: Path,
) -> None:
    configured = settings.model_copy(
        update={"telegram_api_url": telegram.url, "state_path": tmp_path / "state.db"}
    )
    headers = {"Authorization": f"Bearer {settings.webhook_secret.get_secret_value()}"}
    url = f"http://127.0.0.1:{settings.http_port}/grafana"

    deliveries = []
    for status in ("firing", "resolved"):
        application = create_app(configured)
        await application.start()
        try:
            async with (
                ClientSession() as session,
                session.post(url, json=webhook(status), headers=headers) as response,
            ):
                deliveries.append(await response.json())
        finally:
            await application.stop()

    assert [method for method, _ in telegram.calls] == [
        "sendMessage",
        "editMessageText",
        "sendMessage",
    ]
    assert "edited" in str(deliveries[1])


async def test_pressed_button_marks_the_message(
    caplog: pytest.LogCaptureFixture,
    client: ClientSession,
    telegram: FakeTelegram,
) -> None:
    await post(client, webhook())

    telegram.push(press())
    telegram.push(press("mute:morning", message_id=99))
    answers = await telegram.wait_calls("answerCallbackQuery", 2)

    assert [answer["text"] for answer in answers] == ["Taken", "This alert is no longer tracked"]
    (edit,) = await telegram.wait_calls("editMessageText")
    assert "👀 Taken by Ann &lt;Lee&gt;" in edit["text"]
    assert "reply_markup" in edit
    assert await post(client, webhook()) == (200, {"status": "unchanged"})
    # The access log of the fake Bot API contains the token.
    logs = str([record.msg for record in caplog.records if record.name.startswith("app.")])
    assert "button_pressed" in logs
    assert not any(text in logs for text in ("Ann", "Disk is full", "42:TEST"))


async def test_application_starts_and_stops_while_telegram_is_down(
    caplog: pytest.LogCaptureFixture,
    settings: Settings,
) -> None:
    application = create_app(settings)
    await application.start()
    try:
        async with ClientSession(f"http://127.0.0.1:{settings.http_port}") as session:
            async with session.get("/live") as response:
                assert response.status == 200
            async with session.get("/ready") as response:
                assert response.status == 503
    finally:
        await application.stop()

    assert "42:TEST" not in caplog.text


async def test_shutdown_during_a_press_keeps_it_for_the_next_start(
    settings: Settings,
    telegram: FakeTelegram,
    tmp_path: Path,
) -> None:
    configured = settings.model_copy(
        update={"telegram_api_url": telegram.url, "state_path": tmp_path / "state.db"}
    )
    headers = {"Authorization": f"Bearer {settings.webhook_secret.get_secret_value()}"}
    base = f"http://127.0.0.1:{settings.http_port}"

    first = create_app(configured)
    await first.start()
    async with ClientSession(base, headers=headers) as session:
        await post(session, webhook())
    # A flood limit holds the edit until the shutdown.
    telegram.fail(429, "Too Many Requests", retry_after=5)
    telegram.push(press())
    await telegram.wait_calls("editMessageText")
    await first.stop()

    second = create_app(configured)
    await second.start()
    try:
        await telegram.wait_calls("answerCallbackQuery")
    finally:
        await second.stop()

    edits = await telegram.wait_calls("editMessageText", 2)
    assert "Taken by Ann" in edits[-1]["text"]
