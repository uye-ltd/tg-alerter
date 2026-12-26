import asyncio
from datetime import datetime
from typing import Final, final
from zoneinfo import ZoneInfo

import pytest

from app.services.alerts import Alert
from app.services.errors import DeliveryError, EditRejectedError, ServiceError
from app.services.presses import HOUR, NOT_TRACKED, ButtonPresses, is_action, next_morning
from tests.services.test_notifier import INTERVAL, Chat, alert, group, of

A: Final[Alert] = alert("A", critical=True)
B: Final[Alert] = alert("B", critical=True)
A_RESOLVED: Final[Alert] = alert("A", "resolved", critical=True)
B_RESOLVED: Final[Alert] = alert("B", "resolved", critical=True)


@final
class Room:
    """A chat whose messages have working buttons."""

    def __init__(self) -> None:
        self.chat = Chat()
        self.gateway = self.chat.gateway
        self.notify = self.chat.notifier.notify
        self.press = ButtonPresses(
            self.chat.notifier,
            ZoneInfo("Europe/Berlin"),
            clock=lambda: self.chat.now,
        ).press

    @property
    def shown(self) -> str:
        return self.gateway.edited[-1][1]


async def test_only_the_firing_root_message_has_buttons() -> None:
    room = Room()
    await room.notify(of(A))
    await room.notify(of(A, B))
    assert room.gateway.edited_buttons

    await room.notify(of(A_RESOLVED, B_RESOLVED))

    assert not room.gateway.edited_buttons
    assert [sent.buttons for sent in room.gateway.sent] == [True, False, False]
    await room.notify(of(A_RESOLVED, key="b"))
    assert not room.chat.last.buttons


async def test_taking_shows_the_name_and_stops_reminders() -> None:
    room = Room()
    await room.notify(of(A))

    assert await room.press(1, "ack", "Ann <Lee>") == "Taken"

    assert "👀 Taken by Ann &lt;Lee&gt;\n" in room.shown
    assert room.gateway.edited_buttons
    room.chat.now += 10 * INTERVAL
    assert await room.notify(of(A)) == "unchanged"
    assert len(room.gateway.sent) == 1


async def test_a_joined_alert_is_not_acknowledged() -> None:
    room = Room()
    await room.notify(of(A))
    await room.press(1, "ack", "Ann")

    await room.notify(of(A, B))
    assert not room.chat.last.silent
    assert "👀 Taken by Ann (1 of 2 firing alerts)" in room.shown

    room.chat.now += INTERVAL
    assert await room.notify(of(A, B)) == "reminded"
    assert "Still firing: <b>B</b>," in room.chat.last.text


async def test_acknowledgement_ends_when_the_alert_or_the_group_resolves() -> None:
    room = Room()
    await room.notify(of(A, B))
    await room.press(1, "ack", "Ann")
    await room.notify(of(A_RESOLVED, B))
    await room.notify(of(A, B))
    assert "(1 of 2 firing alerts)" in room.shown

    room.chat.now += INTERVAL
    assert await room.notify(of(A, B)) == "reminded"
    assert "Still firing: <b>A</b>," in room.chat.last.text

    await room.notify(of(A_RESOLVED, B_RESOLVED))
    assert "Taken" not in room.shown
    assert await room.notify(of(A, B)) == "sent"
    assert "Taken" not in room.chat.last.text


async def test_later_press_replaces_the_name_and_repeats_are_harmless() -> None:
    room = Room()
    await room.notify(of(A))

    for name in ("Ann", "Ann", "Bob"):
        assert await room.press(1, "ack", name) == "Taken"

    assert len(room.gateway.edited) == 2
    assert "Taken by Bob" in room.shown
    assert "Ann" not in room.shown


async def test_muted_alerts_stay_silent_but_visible_through_resolve_and_refire() -> None:
    room = Room()
    await room.notify(of(A))

    assert await room.press(1, "mute:1h", "Ann") == "Muted for 1 hour"
    assert f'🔇 Muted until <tg-time unix="{int(1000 + HOUR)}"' in room.shown

    room.chat.now += INTERVAL
    assert await room.notify(of(A)) == "unchanged"
    await room.notify(of(A_RESOLVED))
    assert "Muted" not in room.shown
    assert await room.notify(of(A)) == "sent"
    assert room.chat.last.silent
    assert "🔇 Muted until" in room.chat.last.text


async def test_muted_alert_that_joins_again_is_announced_silently() -> None:
    room = Room()
    await room.notify(of(A, B))
    await room.press(1, "mute:1h", "Ann")
    await room.notify(of(A, B_RESOLVED))

    assert await room.notify(of(A, B)) == "edited"

    assert "New: <b>B</b>" in room.chat.last.text
    assert room.chat.last.silent


async def test_new_critical_alert_sounds_in_a_muted_group() -> None:
    room = Room()
    await room.notify(of(A))
    await room.press(1, "mute:1h", "Ann")

    await room.notify(of(A, B))

    assert not room.chat.last.silent
    assert "(1 of 2 firing alerts)" in room.shown
    room.chat.now += INTERVAL
    assert await room.notify(of(A, B)) == "reminded"
    assert "Still firing: <b>B</b>," in room.chat.last.text


async def test_expired_mute_disappears_without_a_new_message_and_reminders_return() -> None:
    room = Room()
    warning = alert("W")
    await room.notify(of(A))
    await room.notify(of(warning, key="b"))
    await room.press(1, "mute:1h", "Ann")
    await room.press(2, "mute:1h", "Ann")
    room.chat.now += HOUR

    assert await room.notify(of(warning, key="b")) == "edited"
    assert "Muted" not in room.shown
    assert len(room.gateway.sent) == 2

    assert await room.notify(of(A)) == "edited"
    assert "Muted" not in room.shown
    assert "Still firing: <b>A</b>" in room.chat.last.text
    assert not room.chat.last.silent


async def test_a_press_replaces_an_earlier_mute() -> None:
    room = Room()
    await room.notify(of(A))
    await room.press(1, "mute:morning", "Ann")
    # 1970-01-01 09:00 in Berlin.
    assert 'unix="28800"' in room.shown

    await room.press(1, "mute:1h", "Ann")

    assert 'unix="4600"' in room.shown


async def test_unknown_and_resolved_messages_are_not_tracked() -> None:
    room = Room()
    await room.notify(of(A))
    await room.notify(of(A_RESOLVED))
    edits = len(room.gateway.edited)

    assert await room.press(1, "ack", "Ann") == NOT_TRACKED
    assert await room.press(99, "mute:1h", "Ann") == NOT_TRACKED

    assert len(room.gateway.edited) == edits
    assert await room.notify(of(A_RESOLVED)) == "unchanged"
    assert await room.notify(of(A)) == "sent"
    assert not room.chat.last.silent


@pytest.mark.parametrize(
    ("error", "delivery"),
    [(DeliveryError("down"), "edited"), (EditRejectedError("deleted"), "sent")],
)
async def test_press_counts_when_the_edit_fails(error: ServiceError, delivery: str) -> None:
    room = Room()
    await room.notify(of(A))
    room.gateway.edit_error = error

    assert await room.press(1, "ack", "Ann") == "Taken"
    assert len(room.gateway.sent) == 1

    if delivery == "edited":
        room.gateway.edit_error = None
    room.chat.now += INTERVAL
    assert await room.notify(of(A)) == delivery
    shown = room.shown if delivery == "edited" else room.chat.last.text
    assert "Taken by Ann" in shown
    assert room.chat.last.silent is (delivery == "sent")


async def test_repeated_press_retries_a_failed_edit() -> None:
    room = Room()
    await room.notify(of(A))
    room.gateway.edit_error = DeliveryError("down")
    await room.press(1, "ack", "Ann")
    room.gateway.edit_error = None

    await room.press(1, "ack", "Ann")

    assert "Taken by Ann" in room.shown


async def test_press_after_an_interrupted_delivery_keeps_the_newer_content() -> None:
    room = Room()
    await room.notify(of(A))
    room.gateway.send_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await room.notify(of(A, B))

    await room.press(1, "ack", "Ann")
    assert "<b>B</b>" in room.shown
    assert "Taken by Ann\n" in room.shown

    room.gateway.send_error = None
    assert await room.notify(of(A, B)) == "edited"
    assert "New: <b>B</b>" in room.chat.last.text


async def test_press_does_not_reopen_an_interrupted_resolution() -> None:
    room = Room()
    await room.notify(of(A))
    room.gateway.send_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await room.notify(of(A_RESOLVED))

    assert await room.press(1, "ack", "Ann") == NOT_TRACKED
    assert "✅" in room.shown


async def test_press_racing_a_notification_keeps_both() -> None:
    room = Room()
    await room.notify(of(A))

    delivery, answer = await asyncio.gather(
        room.notify(of(A, B)),
        room.press(1, "ack", "Ann"),
    )
    assert (delivery, answer) == ("edited", "Taken")
    assert "<b>B</b>" in room.shown
    assert "Taken by Ann\n" in room.shown

    answer, delivery = await asyncio.gather(
        room.press(1, "ack", "Bob"),
        room.notify(of(A_RESOLVED, B_RESOLVED)),
    )
    assert (answer, delivery) == ("Taken", "edited")
    assert "Taken" not in room.shown
    assert not room.gateway.edited_buttons


async def test_warnings_can_be_taken() -> None:
    room = Room()
    await room.notify(group())

    await room.press(1, "ack", " \n ")

    assert "👀 Taken by someone\n" in room.shown


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("2026-01-10T08:59:59+01:00", "2026-01-10T09:00:00+01:00"),
        ("2026-01-10T09:00:00+01:00", "2026-01-11T09:00:00+01:00"),
        # The clocks change on the night of 29 March and of 25 October.
        ("2026-03-28T10:00:00+01:00", "2026-03-29T09:00:00+02:00"),
        ("2026-10-24T10:00:00+02:00", "2026-10-25T09:00:00+01:00"),
        ("2026-10-25T02:30:00+01:00", "2026-10-25T09:00:00+01:00"),
    ],
)
def test_next_morning_follows_the_local_clock(now: str, expected: str) -> None:
    morning = next_morning(datetime.fromisoformat(now).timestamp(), ZoneInfo("Europe/Berlin"))

    assert morning == datetime.fromisoformat(expected).timestamp()


def test_only_known_actions_are_accepted() -> None:
    assert is_action("mute:morning")
    assert not is_action("mute:2h")
    assert not is_action(None)
