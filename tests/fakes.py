from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import final

from aiohttp import web
from aiohttp.test_utils import TestServer


@final
class FakeTelegram:
    """A loopback Bot API that records requests and returns queued failures."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.failures: list[tuple[int, str, int | None]] = []
        self.raw_responses: list[tuple[int, str]] = []
        self.url = ""

    def fail(self, code: int, description: str, retry_after: int | None = None) -> None:
        """Make the next request fail."""
        self.failures.append((code, description, retry_after))

    def respond_raw(self, status: int, body: str) -> None:
        """Answer the next request with an arbitrary body."""
        self.raw_responses.append((status, body))

    async def handle(self, request: web.Request) -> web.Response:
        """Answer one Bot API method."""
        method = request.match_info["method"]
        data = {key: str(value) for key, value in (await request.post()).items()}
        self.calls.append((method, data))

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
        if method == "getMe":
            result = {
                "id": 42,
                "is_bot": True,
                "first_name": "Alerter",
                "can_join_groups": False,
                "can_read_all_group_messages": False,
                "supports_guest_queries": False,
                "supports_inline_queries": False,
                "needs_inline_query_location": False,
                "can_connect_to_business": False,
                "has_main_web_app": False,
                "has_topics_enabled": False,
                "allows_users_to_create_topics": False,
                "has_topic_sidebar": False,
                "can_manage_bots": False,
                "supports_join_request_queries": False,
            }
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
        yield fake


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
