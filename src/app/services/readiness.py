import asyncio
import time
from collections.abc import Callable
from typing import Protocol, final

import structlog


class Probe(Protocol):
    """Check that an external dependency answers."""

    async def check(self) -> None:
        """Raise when the dependency is unavailable."""
        ...


@final
class Readiness:
    """Cache the result of a probe so that health checks do not reach the dependency each time."""

    def __init__(
        self,
        probe: Probe,
        timeout: float,
        ttl: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._probe = probe
        self._timeout = timeout
        self._ttl = ttl
        self._clock = clock
        self._lock = asyncio.Lock()
        self._result = False
        self._expires = float("-inf")

    async def is_ready(self) -> bool:
        """Return the cached probe result, refreshing it when it expires."""
        async with self._lock:
            if self._clock() >= self._expires:
                try:
                    async with asyncio.timeout(self._timeout):
                        await self._probe.check()
                    self._result = True
                except Exception as error:  # noqa: BLE001 - any probe failure means unavailable
                    # The error text may contain a URL with the token.
                    structlog.get_logger().warning(
                        "readiness_failed",
                        reason=type(error).__name__,
                    )
                    self._result = False
                self._expires = self._clock() + self._ttl
            return self._result
