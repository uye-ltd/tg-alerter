import asyncio
from typing import Final, final

import httpx

from app.services.errors import MonitorError

# Seconds for the whole ping, so that the sender of the heartbeat gets its answer in time.
PING_TIMEOUT: Final[float] = 5.0


@final
class HttpMonitor:
    """Ping a monitor by requesting its secret URL."""

    def __init__(self, url: str, timeout: float = PING_TIMEOUT) -> None:
        self._url = url
        self._timeout = timeout
        # Proxy and certificate variables of the environment are ignored, as by the bot client.
        # A redirect is not a confirmed ping. The client limits each step, ping() the whole request.
        self._client = httpx.AsyncClient(follow_redirects=False, timeout=timeout, trust_env=False)

    async def ping(self) -> None:
        """Request the URL; errors carry only a type name or a status code."""
        try:
            async with asyncio.timeout(self._timeout):
                response = await self._client.get(self._url)
        except Exception as error:  # noqa: BLE001 - any error text may contain the secret URL
            raise MonitorError(type(error).__name__) from None
        if not response.is_success:
            raise MonitorError(f"HTTP {response.status_code}")

    async def close(self) -> None:
        """Close the pooled connections."""
        await self._client.aclose()
