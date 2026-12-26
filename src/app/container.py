from dataclasses import dataclass
from typing import final

from opentelemetry.trace import Tracer

from app.config import Settings
from app.services.heartbeat import Heartbeat
from app.services.notifier import AlertNotifier
from app.services.readiness import Readiness


@final
@dataclass(frozen=True)
class AppContainer:
    """Hold settings and services owned by one application."""

    settings: Settings
    notifier: AlertNotifier
    readiness: Readiness
    heartbeat: Heartbeat | None
    tracer: Tracer
