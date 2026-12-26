import pytest

from app.infra.heartbeat import HttpMonitor
from app.services.errors import MonitorError
from tests.fakes import fake_monitor


async def test_a_silent_monitor_times_out() -> None:
    async with fake_monitor() as monitor:
        monitor.responding.clear()
        client = HttpMonitor(monitor.url, timeout=0.2)
        try:
            with pytest.raises(MonitorError, match=r"^TimeoutError$"):
                await client.ping()
        finally:
            await client.close()


async def test_errors_name_only_their_type() -> None:
    client = HttpMonitor("http://[secret-check-id")
    try:
        with pytest.raises(MonitorError) as raised:
            await client.ping()
    finally:
        await client.close()

    assert "secret" not in str(raised.value)
    assert raised.value.__suppress_context__
