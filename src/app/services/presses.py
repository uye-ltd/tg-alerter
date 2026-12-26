import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, tzinfo
from typing import Final, Literal, TypeIs, assert_never, final

from app.services.alerts import AlertGroup
from app.services.marks import Marks
from app.services.notifier import AlertNotifier

HOUR: Final[float] = 3600.0
MORNING_HOUR: Final[int] = 9

type Action = Literal["ack", "mute:1h", "mute:morning"]

ANSWERS: Final[Mapping[Action, str]] = {
    "ack": "Taken",
    "mute:1h": "Muted for 1 hour",
    "mute:morning": "Muted until 09:00",
}
NOT_TRACKED: Final[str] = "This alert is no longer tracked"


def is_action(value: str | None) -> TypeIs[Action]:
    """Tell whether a value names a button."""
    return value in ANSWERS


def next_morning(now: float, timezone: tzinfo) -> float:
    """Find the next 09:00 on the local clock."""
    local = datetime.fromtimestamp(now, timezone)
    morning = local.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0, fold=0)
    if morning.timestamp() <= now:
        # This moves the local clock by a day, which can last 23 or 25 hours.
        morning += timedelta(days=1)
    return morning.timestamp()


@final
class ButtonPresses:
    """Apply button presses to the alerts under a message."""

    def __init__(
        self,
        notifier: AlertNotifier,
        timezone: tzinfo,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._notifier = notifier
        self._timezone = timezone
        self._clock = clock

    async def press(self, message_id: int, action: Action, name: str) -> str:
        """Record a press and return the short answer for the person who pressed."""
        now = self._clock()

        def change(marks: Marks, group: AlertGroup) -> Marks:
            match action:
                case "ack":
                    return marks.take(group, name)
                case "mute:1h":
                    return marks.mute(group, now + HOUR)
                case "mute:morning":
                    return marks.mute(group, next_morning(now, self._timezone))
                case _:
                    assert_never(action)

        return ANSWERS[action] if await self._notifier.mark(message_id, change) else NOT_TRACKED
