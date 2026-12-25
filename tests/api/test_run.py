import asyncio
import signal
from collections.abc import Callable

import pytest

from app import main
from app.config import Settings


async def test_run_stops_on_signal(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    application = main.create_app(settings)
    handlers: dict[int, Callable[[], None]] = {}
    started = asyncio.Event()
    original_start = application.start

    async def start() -> None:
        await original_start()
        started.set()

    monkeypatch.setattr(application, "start", start)
    monkeypatch.setattr(main, "create_app", lambda: application)
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", handlers.__setitem__)

    task = asyncio.create_task(main.run())
    await started.wait()
    handlers[signal.SIGTERM]()
    await asyncio.wait_for(task, timeout=5)

    assert set(handlers) == {signal.SIGINT, signal.SIGTERM}
