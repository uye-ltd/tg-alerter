from typing import Literal, Protocol, final

import structlog

from app.services.errors import MonitorError
from app.services.readiness import Readiness

type HeartbeatOutcome = Literal["ok", "telegram_unavailable", "monitor_failed"]


class Monitor(Protocol):
    """The external monitor that alerts when pings stop."""

    async def ping(self) -> None:
        """Report that alerts can be delivered; raise MonitorError when it is not accepted."""
        ...


@final
class Heartbeat:
    """Pass a heartbeat of the alert sender on to the monitor while Telegram is reachable."""

    def __init__(self, readiness: Readiness, monitor: Monitor) -> None:
        self._readiness = readiness
        self._monitor = monitor

    async def beat(self) -> HeartbeatOutcome:
        """Ping the monitor unless Telegram is unreachable."""
        if not await self._readiness.is_ready():
            return "telegram_unavailable"
        try:
            await self._monitor.ping()
        except MonitorError as error:
            structlog.get_logger().warning("monitor_ping_failed", reason=str(error))
            return "monitor_failed"
        return "ok"
