import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, final

import pytest

from app.services.alerts import Alert, AlertGroup, AlertStatus
from app.services.errors import DeliveryError, EditRejectedError
from app.services.notifier import MAX_GROUPS, AlertNotifier, DeliveryStore
from app.services.readiness import Readiness

INTERVAL: Final[float] = 100.0


@final
@dataclass(frozen=True)
class Sent:
    text: str
    silent: bool
    reply_to: int | None
    buttons: bool = False


@final
class Gateway:
    def __init__(self) -> None:
        self.sent: list[Sent] = []
        self.edited: list[tuple[int, str]] = []
        # Whether the last edit left the buttons in place.
        self.edited_buttons = False
        self.send_error: Exception | None = None
        self.edit_error: Exception | None = None

    async def send(
        self,
        text: str,
        *,
        silent: bool,
        buttons: bool = False,
        reply_to: int | None = None,
    ) -> int:
        await asyncio.sleep(0)
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(Sent(text, silent, reply_to, buttons))
        return len(self.sent)

    async def edit(self, message_id: int, text: str, *, buttons: bool) -> None:
        await asyncio.sleep(0)
        if self.edit_error is not None:
            raise self.edit_error
        self.edited.append((message_id, text))
        self.edited_buttons = buttons


@final
class Chat:
    """A notifier with an in-memory gateway and a manual clock."""

    def __init__(
        self,
        max_groups: int = MAX_GROUPS,
        store: DeliveryStore | None = None,
    ) -> None:
        self.gateway = Gateway()
        self.now = 1000.0
        self.notifier = AlertNotifier(
            self.gateway,
            remind_interval=INTERVAL,
            max_groups=max_groups,
            clock=lambda: self.now,
            store=store,
        )

    @property
    def last(self) -> Sent:
        return self.gateway.sent[-1]


def alert(
    name: str = "A",
    status: AlertStatus = "firing",
    *,
    critical: bool = False,
    summary: str = "s",
    fingerprint: str = "",
) -> Alert:
    return Alert(
        status=status,
        labels={"alertname": name, "severity": "critical" if critical else "warning"},
        annotations={"summary": summary},
        starts_at=datetime(2026, 1, 1, tzinfo=UTC),
        fingerprint=fingerprint,
    )


def of(*alerts: Alert, key: str = "a") -> AlertGroup:
    firing = any(alert.status == "firing" for alert in alerts)
    return AlertGroup(key=key, status="firing" if firing else "resolved", alerts=alerts)


def group(status: AlertStatus = "firing", key: str = "a", summary: str = "s") -> AlertGroup:
    return of(alert(status=status, summary=summary), key=key)


async def test_changes_edit_and_concurrent_duplicates_send_once() -> None:
    chat = Chat()

    results = await asyncio.gather(chat.notifier.notify(group()), chat.notifier.notify(group()))

    assert list(results) == ["sent", "unchanged"]
    assert await chat.notifier.notify(group(summary="worse")) == "edited"
    assert len(chat.gateway.sent) == 1


@pytest.mark.parametrize("critical", [True, False])
async def test_only_critical_groups_sound(critical: bool) -> None:
    chat = Chat()

    await chat.notifier.notify(of(alert("A"), alert("B", critical=critical)))

    assert chat.last.silent is not critical


async def test_refiring_after_resolve_sends_a_new_message() -> None:
    chat = Chat()
    await chat.notifier.notify(of(alert(critical=True)))
    await chat.notifier.notify(of(alert(status="resolved", critical=True)))
    assert chat.last == Sent("✅ Resolved", silent=True, reply_to=1)

    assert await chat.notifier.notify(of(alert(critical=True))) == "sent"
    assert (chat.last.silent, chat.last.reply_to) == (False, None)


async def test_resolve_of_an_unknown_group_is_one_silent_message() -> None:
    chat = Chat()
    resolved = of(alert(status="resolved", critical=True))

    assert await chat.notifier.notify(resolved) == "sent"
    assert await chat.notifier.notify(resolved) == "unchanged"
    assert [sent.silent for sent in chat.gateway.sent] == [True]


async def test_resolved_group_is_announced_once() -> None:
    chat = Chat()
    await chat.notifier.notify(group())
    await chat.notifier.notify(group("resolved"))

    assert await chat.notifier.notify(group("resolved", summary="later")) == "edited"
    assert len(chat.gateway.sent) == 2


@pytest.mark.parametrize("critical", [True, False])
async def test_joined_alert_is_announced_in_a_reply(critical: bool) -> None:
    chat = Chat()
    await chat.notifier.notify(of(alert("A", critical=True)))

    joined = of(alert("A", critical=True), alert("B", critical=critical))
    assert await chat.notifier.notify(joined) == "edited"

    assert "New: <b>B</b> — s" in chat.last.text
    assert "<b>A</b>" not in chat.last.text
    assert (chat.last.silent, chat.last.reply_to) == (not critical, 1)
    assert len(chat.gateway.edited) == 1


async def test_alert_that_fires_again_inside_a_firing_group_is_new() -> None:
    chat = Chat()
    both = of(alert("A"), alert("B", critical=True))
    await chat.notifier.notify(both)
    await chat.notifier.notify(of(alert("A"), alert("B", "resolved", critical=True)))
    assert len(chat.gateway.sent) == 1

    await chat.notifier.notify(both)

    assert "New: <b>B</b>" in chat.last.text
    assert not chat.last.silent


async def test_fingerprint_identifies_an_alert_whose_labels_change() -> None:
    chat = Chat()
    await chat.notifier.notify(of(alert("A", fingerprint="f")))

    assert await chat.notifier.notify(of(alert("B", fingerprint="f"))) == "edited"
    assert len(chat.gateway.sent) == 1


async def test_reminders_are_measured_from_the_last_sound() -> None:
    chat = Chat()
    first = of(alert("A", critical=True))
    joined = of(alert("A", critical=True), alert("B"))
    await chat.notifier.notify(first)

    chat.now += INTERVAL - 1
    assert await chat.notifier.notify(joined) == "edited"
    assert chat.last.silent
    assert await chat.notifier.notify(joined) == "unchanged"

    chat.now += 1
    assert await chat.notifier.notify(joined) == "reminded"
    assert "Still firing: <b>A</b>" in chat.last.text
    assert (chat.last.silent, chat.last.reply_to) == (False, 1)
    assert await chat.notifier.notify(joined) == "unchanged"

    chat.now += INTERVAL
    assert await chat.notifier.notify(joined) == "reminded"


async def test_warnings_and_resolved_groups_are_not_reminded() -> None:
    chat = Chat()
    resolved = of(alert(status="resolved", critical=True), key="b")
    await chat.notifier.notify(group())
    await chat.notifier.notify(of(alert(critical=True), key="b"))
    await chat.notifier.notify(resolved)

    chat.now += 10 * INTERVAL

    assert await chat.notifier.notify(group()) == "unchanged"
    assert await chat.notifier.notify(resolved) == "unchanged"


async def test_new_critical_alert_replaces_a_due_reminder() -> None:
    chat = Chat()
    await chat.notifier.notify(of(alert("A", critical=True)))
    chat.now += INTERVAL
    joined = of(alert("A", critical=True), alert("B", critical=True))

    assert await chat.notifier.notify(joined) == "edited"
    assert len(chat.gateway.sent) == 2
    assert "Still firing" not in chat.last.text
    assert not chat.last.silent
    assert await chat.notifier.notify(joined) == "unchanged"


@pytest.mark.parametrize("extra", [(), (alert("B"),)])
async def test_due_reminder_is_part_of_the_reply_to_a_change(extra: tuple[Alert, ...]) -> None:
    chat = Chat()
    await chat.notifier.notify(of(alert("A", critical=True)))
    chat.now += INTERVAL
    changed = of(alert("A", critical=True, summary="worse"), *extra)

    assert await chat.notifier.notify(changed) == "edited"

    assert len(chat.gateway.sent) == 2
    assert "Still firing: <b>A</b>" in chat.last.text
    assert ("New: <b>B</b>" in chat.last.text) is bool(extra)
    assert not chat.last.silent
    assert await chat.notifier.notify(changed) == "unchanged"


@pytest.mark.parametrize("critical", [True, False])
async def test_rejected_edit_falls_back_to_a_new_message(critical: bool) -> None:
    chat = Chat()
    await chat.notifier.notify(of(alert("A", critical=True)))
    chat.gateway.edit_error = EditRejectedError("message to edit not found")
    joined = of(alert("A", critical=True), alert("B", critical=critical))

    assert await chat.notifier.notify(joined) == "sent"
    assert len(chat.gateway.sent) == 2
    assert (chat.last.silent, chat.last.reply_to) == (not critical, None)

    chat.now += INTERVAL
    assert await chat.notifier.notify(joined) == "reminded"
    assert chat.last.reply_to == 2


async def test_failed_delivery_is_retried_on_the_next_notification() -> None:
    chat = Chat()
    await chat.notifier.notify(group())
    chat.gateway.edit_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await chat.notifier.notify(group("resolved"))
    chat.gateway.edit_error = None

    assert await chat.notifier.notify(group("resolved")) == "edited"


async def test_failed_reply_repeats_the_edit_and_the_reply() -> None:
    chat = Chat()
    joined = of(alert("A"), alert("B", critical=True))
    await chat.notifier.notify(group())
    chat.gateway.send_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await chat.notifier.notify(joined)
    chat.gateway.send_error = None

    assert await chat.notifier.notify(joined) == "edited"
    assert len(chat.gateway.edited) == 2
    assert "New: <b>B</b>" in chat.last.text
    assert await chat.notifier.notify(joined) == "unchanged"


async def test_failed_reply_does_not_leave_a_stale_message() -> None:
    chat = Chat()
    await chat.notifier.notify(group())
    chat.gateway.send_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await chat.notifier.notify(of(alert("A"), alert("B")))

    assert await chat.notifier.notify(group()) == "edited"
    assert chat.gateway.edited[-1][1] == chat.gateway.sent[0].text


async def test_failed_reminder_stays_due() -> None:
    chat = Chat()
    firing = of(alert(critical=True))
    await chat.notifier.notify(firing)
    chat.now += INTERVAL
    chat.gateway.send_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await chat.notifier.notify(firing)
    chat.gateway.send_error = None

    assert await chat.notifier.notify(firing) == "reminded"


async def test_oldest_groups_are_forgotten() -> None:
    chat = Chat(max_groups=1)
    await chat.notifier.notify(group(key="a"))
    await chat.notifier.notify(group(key="b"))

    assert await chat.notifier.notify(group(key="a")) == "sent"


async def test_repeated_groups_are_not_forgotten() -> None:
    chat = Chat(max_groups=2)
    await chat.notifier.notify(group(key="active"))

    for key in ("b", "c", "d"):
        await chat.notifier.notify(group(key=key))
        assert await chat.notifier.notify(group(key="active")) == "unchanged"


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
