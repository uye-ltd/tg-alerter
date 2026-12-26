import hmac
import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

import structlog
from aiohttp import web
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import ValidationError

from app.api.schemas import GrafanaWebhook
from app.container import AppContainer
from app.core.metrics import ALERTS_RECEIVED, HEARTBEATS, TELEGRAM_MESSAGES
from app.services.errors import DeliveryError
from app.services.heartbeat import HeartbeatOutcome

CONTAINER: Final[web.AppKey[AppContainer]] = web.AppKey("container", AppContainer)


HEARTBEAT_ERRORS: Final[Mapping[HeartbeatOutcome, tuple[int, str]]] = MappingProxyType(
    {
        "telegram_unavailable": (503, "telegram unavailable"),
        "monitor_failed": (502, "monitor failed"),
    }
)


def _authorized(request: web.Request) -> bool:
    secret = request.app[CONTAINER].settings.webhook_secret.get_secret_value()
    header = request.headers.get("Authorization", "")
    return hmac.compare_digest(
        header.encode("utf-8", errors="surrogateescape"),
        f"Bearer {secret}".encode(),
    )


def _unauthorized() -> web.Response:
    return web.json_response(
        {"error": "unauthorized"},
        status=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def grafana(request: web.Request) -> web.Response:
    """Deliver one Grafana notification to Telegram."""
    if not _authorized(request):
        return _unauthorized()

    body = await request.read()
    try:
        payload = GrafanaWebhook.model_validate_json(body)
    except ValidationError as error:
        # Input values are left out because alert content does not belong in logs.
        structlog.get_logger().warning(
            "webhook_rejected",
            errors=error.errors(include_input=False, include_url=False, include_context=False)[:5],
        )
        return web.json_response({"error": "invalid payload"}, status=400)

    for alert in payload.alerts:
        ALERTS_RECEIVED.labels(status=alert.status).inc()

    container = request.app[CONTAINER]
    with container.tracer.start_as_current_span("grafana.webhook"):
        try:
            delivery = await container.notifier.notify(payload.to_group())
        except DeliveryError as error:
            TELEGRAM_MESSAGES.labels(outcome="failed").inc()
            structlog.get_logger().warning(
                "delivery_failed",
                reason=str(error),
                retry_after=error.retry_after,
            )
            if error.retry_after is None:
                return web.json_response({"error": "delivery failed"}, status=502)
            return web.json_response(
                {"error": "rate limited"},
                status=503,
                headers={"Retry-After": str(math.ceil(error.retry_after))},
            )

    if delivery != "unchanged":
        TELEGRAM_MESSAGES.labels(outcome=delivery).inc()
    structlog.get_logger().info("delivery_done", result=delivery, status=payload.status)

    return web.json_response({"status": delivery})


async def heartbeat(request: web.Request) -> web.Response:
    """Ping the external monitor for a heartbeat of the alert sender."""
    if not _authorized(request):
        return _unauthorized()

    use_case = request.app[CONTAINER].heartbeat
    if use_case is None:
        return web.json_response({"error": "heartbeat is not configured"}, status=404)

    # The body is ignored; reading it applies the size limit.
    await request.read()
    outcome = await use_case.beat()
    HEARTBEATS.labels(outcome=outcome).inc()

    if outcome == "ok":
        return web.json_response({"status": "ok"})
    status, message = HEARTBEAT_ERRORS[outcome]
    return web.json_response({"error": message}, status=status)


async def live(_: web.Request) -> web.Response:
    """Report that the process and HTTP server are alive."""
    return web.json_response({"status": "ok"})


async def ready(request: web.Request) -> web.Response:
    """Report whether Telegram showed the chat to the bot at the last cached check."""
    healthy = await request.app[CONTAINER].readiness.is_ready()
    status = "ok" if healthy else "unavailable"
    return web.json_response(
        {"status": status, "dependencies": {"telegram": status}},
        status=200 if healthy else 503,
    )


async def metrics(_: web.Request) -> web.Response:
    """Expose Prometheus metrics."""
    return web.Response(body=generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


def create_http_app(container: AppContainer) -> web.Application:
    """Build the aiohttp application with all routes."""
    app = web.Application(client_max_size=container.settings.max_body_bytes)
    app[CONTAINER] = container
    app.router.add_post("/grafana", grafana)
    app.router.add_post("/heartbeat", heartbeat)
    app.router.add_get("/live", live)
    app.router.add_get("/ready", ready)
    app.router.add_get("/metrics", metrics)
    return app
