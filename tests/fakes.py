import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import final

from aiohttp import web
from aiohttp.test_utils import TestServer


@final
class FakeTelegram:
    """A loopback Bot API that records requests and returns queued failures.

    Polling is recorded and fails separately, so that it does not disturb other requests.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.failures: list[tuple[int, str, int | None]] = []
        self.raw_responses: list[tuple[int, str]] = []
        self.url = ""
        self.polls: list[dict[str, str]] = []
        self.poll_failures: list[web.Response] = []
        self._updates: list[dict[str, object]] = []
        self._closed = False
        # Set on every request, update and shutdown; waiters check their own condition.
        self._activity = asyncio.Event()

    def fail(self, code: int, description: str, retry_after: int | None = None) -> None:
        """Make the next request fail."""
        self.failures.append((code, description, retry_after))

    def respond_raw(self, status: int, body: str) -> None:
        """Answer the next request with an arbitrary body."""
        self.raw_responses.append((status, body))

    def fail_poll(self, status: int, body: str) -> None:
        """Make the next getUpdates request fail."""
        self.poll_failures.append(web.Response(status=status, text=body))

    def push(self, update: dict[str, object]) -> None:
        """Queue an update until a later offset confirms it."""
        self._updates.append({"update_id": 100 + len(self._updates)} | update)
        self._notify()

    def close(self) -> None:
        """Release the open getUpdates requests."""
        self._closed = True
        self._notify()

    async def wait_polls(self, count: int) -> None:
        """Wait until getUpdates was requested a number of times."""
        while len(self.polls) < count:
            await self._activity.wait()

    async def wait_calls(self, method: str, count: int = 1) -> list[dict[str, str]]:
        """Wait until a method was requested a number of times and return its requests."""
        while len(found := [data for name, data in self.calls if name == method]) < count:
            await self._activity.wait()
        return found

    def _notify(self) -> None:
        # Waiters are woken now; clearing makes them wait for the next event.
        self._activity.set()
        self._activity.clear()

    async def _get_updates(self, data: dict[str, str]) -> web.Response:
        self.polls.append(data)
        self._notify()
        if self.poll_failures:
            return self.poll_failures.pop(0)

        offset = int(data.get("offset", 0))
        while True:
            updates = [item for item in self._updates if int(str(item["update_id"])) >= offset]
            if updates or self._closed:
                limit = int(data.get("limit", 100))
                return web.json_response({"ok": True, "result": updates[:limit]})
            await self._activity.wait()

    async def handle(self, request: web.Request) -> web.Response:
        """Answer one Bot API method."""
        method = request.match_info["method"]
        data = {key: str(value) for key, value in (await request.post()).items()}
        if method == "getUpdates":
            return await self._get_updates(data)
        self.calls.append((method, data))
        self._notify()

        if self.raw_responses:
            status, text = self.raw_responses.pop(0)
            return web.Response(status=status, text=text)

        if self.failures:
            code, description, retry_after = self.failures.pop(0)
            body: dict[str, object] = {
                "ok": False,
                "error_code": code,
                "description": description,
            }
            if retry_after is not None:
                body["parameters"] = {"retry_after": retry_after}
            return web.json_response(body, status=code)

        result: dict[str, object]
        if method == "getChat":
            result = {
                "id": int(data["chat_id"]),
                "type": "supergroup",
                "accent_color_id": 0,
                "max_reaction_count": 11,
                "accepted_gift_types": {
                    "unlimited_gifts": False,
                    "limited_gifts": False,
                    "unique_gifts": False,
                    "premium_subscription": False,
                    "gifts_from_channels": False,
                },
            }
        elif method == "answerCallbackQuery":
            return web.json_response({"ok": True, "result": True})
        else:
            result = {
                "message_id": int(data.get("message_id", len(self.calls))),
                "date": 0,
                "chat": {"id": int(data["chat_id"]), "type": "supergroup"},
                "text": data["text"],
            }
        return web.json_response({"ok": True, "result": result})


@asynccontextmanager
async def fake_telegram() -> AsyncIterator[FakeTelegram]:
    """Serve a fake Bot API on a loopback port."""
    fake = FakeTelegram()
    app = web.Application()
    app.router.add_post("/bot{token}/{method}", fake.handle)
    async with TestServer(app) as server:
        fake.url = str(server.make_url("")).rstrip("/")
        try:
            yield fake
        finally:
            fake.close()


@final
class FakeMonitor:
    """A loopback heartbeat monitor that records pings and answers as told."""

    def __init__(self) -> None:
        self.url = ""
        self.pings: list[str] = []
        self.status = 200
        self.headers: dict[str, str] = {}
        # Cleared to hold the answers until shutdown.
        self.responding = asyncio.Event()
        self.responding.set()

    async def handle(self, request: web.Request) -> web.Response:
        """Record a ping and answer it."""
        self.pings.append(request.path_qs)
        await self.responding.wait()
        return web.Response(status=self.status, headers=self.headers, text="OK")


@asynccontextmanager
async def fake_monitor() -> AsyncIterator[FakeMonitor]:
    """Serve a fake monitor on a loopback port."""
    fake = FakeMonitor()
    app = web.Application()
    app.router.add_get("/{path:.*}", fake.handle)
    # An access log would put the secret path into the captured output.
    server = TestServer(app)
    await server.start_server(access_log=None)
    async with server:
        fake.url = str(server.make_url("/ping/secret-check-id"))
        try:
            yield fake
        finally:
            fake.responding.set()


def press(
    action: str | None = "ack",
    message_id: int = 1,
    chat_id: int = -100123,
    **query: object,
) -> dict[str, object]:
    """Build an update for a pressed button; None removes a field of the query."""
    fields: dict[str, object | None] = {
        "id": "q1",
        "from": {"id": 7, "is_bot": False, "first_name": "Ann", "last_name": "<Lee>"},
        "chat_instance": "1",
        "message": {
            "message_id": message_id,
            "date": 1,
            "chat": {"id": chat_id, "type": "supergroup"},
        },
        "data": action,
    }
    fields |= query
    return {"callback_query": {key: value for key, value in fields.items() if value is not None}}


def webhook(status: str = "firing", summary: str = "Disk is full") -> dict[str, object]:
    """Build a Grafana webhook body, including fields the service ignores."""
    return {
        "receiver": "tg-alerter",
        "status": status,
        "orgId": 1,
        "version": "1",
        "groupKey": '{}/{}:{alertname="DiskFull"}',
        "truncatedAlerts": 0,
        "title": "ignored",
        "state": "alerting",
        "message": "ignored",
        "externalURL": "https://grafana.example.com/",
        "alerts": [
            {
                "status": status,
                "labels": {"alertname": "DiskFull", "instance": "uyecast"},
                "annotations": {"summary": summary, "description": "Below 5% <free> & falling"},
                "startsAt": "2026-01-01T12:00:00+02:00",
                "endsAt": (
                    "0001-01-01T00:00:00Z" if status == "firing" else "2026-01-01T12:14:00.5+02:00"
                ),
                "values": None,
                "generatorURL": "https://grafana.example.com/alerting/grafana/abc/view",
                "fingerprint": "f1",
                "silenceURL": "https://grafana.example.com/silence",
                "dashboardURL": "",
                "panelURL": "",
            }
        ],
    }


def alertmanager_webhook() -> dict[str, object]:
    """Build a firing Prometheus Alertmanager webhook body, version 4."""
    labels = {"alertname": "EndpointDown", "severity": "critical", "instance": "cast"}
    return {
        "version": "4",
        "groupKey": '{}:{alertname="EndpointDown"}',
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "tg-alerter",
        "groupLabels": {"alertname": "EndpointDown"},
        "commonLabels": labels,
        "commonAnnotations": {"summary": "Probe cast is failing"},
        "externalURL": "http://alertmanager:9093",
        "alerts": [
            {
                "status": "firing",
                "labels": labels,
                "annotations": {"summary": "Probe cast is failing"},
                "startsAt": "2026-01-01T12:00:00.123456789Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://prometheus:9090/graph?g0.expr=probe_success+%3D%3D+0",
                "fingerprint": "a1b2c3d4e5f60718",
            }
        ],
    }
