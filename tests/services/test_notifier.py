import asyncio
from datetime import UTC, datetime
from typing import final

import pytest

from app.services.alerts import Alert, AlertGroup, AlertStatus
from app.services.errors import DeliveryError, EditRejectedError
from app.services.notifier import AlertNotifier
from app.services.readiness import Readiness


@final
class Gateway:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.edited: list[tuple[int, str]] = []
        self.send_error: Exception | None = None
        self.edit_error: Exception | None = None

    async def send(self, text: str) -> int:
        await asyncio.sleep(0)
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(text)
        return len(self.sent)

    async def edit(self, message_id: int, text: str) -> None:
        if self.edit_error is not None:
            raise self.edit_error
        self.edited.append((message_id, text))


def group(status: AlertStatus = "firing", key: str = "a", summary: str = "s") -> AlertGroup:
    alert = Alert(
        status=status,
        labels={"alertname": "A"},
        annotations={"summary": summary},
        starts_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    return AlertGroup(key=key, status=status, alerts=(alert,))


async def test_changes_edit_and_concurrent_duplicates_send_once() -> None:
    gateway = Gateway()
    notifier = AlertNotifier(gateway)

    results = await asyncio.gather(notifier.notify(group()), notifier.notify(group()))

    assert list(results) == ["sent", "unchanged"]
    assert await notifier.notify(group(summary="worse")) == "edited"


async def test_refiring_after_resolve_sends_a_new_message() -> None:
    notifier = AlertNotifier(Gateway())
    await notifier.notify(group())
    await notifier.notify(group("resolved"))

    assert await notifier.notify(group()) == "sent"


async def test_resolve_of_an_unknown_group_is_sent() -> None:
    assert await AlertNotifier(Gateway()).notify(group("resolved")) == "sent"


async def test_rejected_edit_falls_back_to_a_new_message() -> None:
    gateway = Gateway()
    notifier = AlertNotifier(gateway)
    await notifier.notify(group())
    gateway.edit_error = EditRejectedError("message to edit not found")

    assert await notifier.notify(group("resolved")) == "sent"
    assert len(gateway.sent) == 2


async def test_failed_delivery_is_retried_on_the_next_notification() -> None:
    gateway = Gateway()
    notifier = AlertNotifier(gateway)
    await notifier.notify(group())
    gateway.edit_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await notifier.notify(group("resolved"))
    gateway.edit_error = None

    assert await notifier.notify(group("resolved")) == "edited"


async def test_oldest_groups_are_forgotten() -> None:
    notifier = AlertNotifier(Gateway(), max_groups=1)
    await notifier.notify(group(key="a"))
    await notifier.notify(group(key="b"))

    assert await notifier.notify(group(key="a")) == "sent"


async def test_repeated_groups_are_not_forgotten() -> None:
    notifier = AlertNotifier(Gateway(), max_groups=2)
    await notifier.notify(group(key="active"))

    for key in ("b", "c", "d"):
        await notifier.notify(group(key=key))
        assert await notifier.notify(group(key="active")) == "unchanged"


async def test_readiness_is_cached_until_it_expires() -> None:
    now = [0.0]
    calls = [0]

    @final
    class Probe:
        async def check(self) -> None:
            calls[0] += 1
            if calls[0] > 1:
                raise OSError

    readiness = Readiness(Probe(), timeout=1, ttl=10, clock=lambda: now[0])

    assert await readiness.is_ready()
    assert await readiness.is_ready()
    now[0] = 10
    assert not await readiness.is_ready()
    assert calls[0] == 2
