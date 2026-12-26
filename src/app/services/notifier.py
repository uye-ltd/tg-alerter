import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Final, Literal, Protocol, final

from app.services.alerts import Alert, AlertGroup, AlertStatus
from app.services.errors import EditRejectedError
from app.services.rendering import render, render_resolved, render_update

MAX_GROUPS: Final[int] = 1000

type Delivery = Literal["sent", "edited", "reminded", "unchanged"]


class MessageGateway(Protocol):
    """Send and edit HTML messages in the alert chat."""

    async def send(self, text: str, *, silent: bool, reply_to: int | None = None) -> int:
        """Post a message, optionally as a reply, and return its ID."""
        ...

    async def edit(self, message_id: int, text: str) -> None:
        """Replace the text of an earlier message."""
        ...


@final
@dataclass(frozen=True)
class _Posted:
    message_id: int
    # None while an unfinished delivery leaves the shown text uncertain.
    text: str | None
    status: AlertStatus
    firing: frozenset[str]
    # Wall-clock time of the last delivery with sound.
    last_sound: float | None


def _critical(alerts: tuple[Alert, ...]) -> tuple[Alert, ...]:
    return tuple(alert for alert in alerts if alert.is_critical)


@final
class AlertNotifier:
    """Keep one Telegram message per alert group, remembered in process memory."""

    def __init__(
        self,
        gateway: MessageGateway,
        remind_interval: float,
        max_groups: int = MAX_GROUPS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._gateway = gateway
        self._remind_interval = remind_interval
        self._max_groups = max_groups
        self._clock = clock
        self._posted: OrderedDict[str, _Posted] = OrderedDict()
        # One chat shares one rate limit, so deliveries are serialised.
        self._lock = asyncio.Lock()

    async def notify(self, group: AlertGroup) -> Delivery:
        """Bring the chat up to date with a group; only critical alerts notify with sound."""
        text = render(group)

        async with self._lock:
            previous = self._posted.get(group.key)
            # A group that fires again after resolving is a new incident and needs a new message.
            if previous is None or (previous.status == "resolved" and group.status == "firing"):
                return await self._post(group, text, sound=bool(_critical(group.firing)))
            return await self._update(group, text, previous)

    async def _post(
        self,
        group: AlertGroup,
        text: str,
        *,
        sound: bool,
        last_sound: float | None = None,
    ) -> Delivery:
        message_id = await self._gateway.send(text, silent=not sound)
        self._remember(group, message_id, text, self._clock() if sound else last_sound)
        return "sent"

    async def _update(self, group: AlertGroup, text: str, previous: _Posted) -> Delivery:
        """Edit the message and reply to it, because Telegram does not notify about edits."""
        joined = tuple(alert for alert in group.firing if alert.identity not in previous.firing)
        # The sound of a new critical alert makes a reminder redundant.
        overdue = () if _critical(joined) else self._overdue(group, previous)
        sound = bool(_critical(joined) or overdue)

        reply = None
        if joined or overdue:
            reply = render_update(joined, overdue)
        elif previous.status == "firing" and group.status == "resolved":
            reply = render_resolved(group)

        changed = bool(joined) or text != previous.text
        if changed:
            # If the edit or the reply fails, the next notification must edit again.
            self._posted[group.key] = replace(previous, text=None)
            try:
                await self._gateway.edit(previous.message_id, text)
            except EditRejectedError:
                return await self._post(group, text, sound=sound, last_sound=previous.last_sound)
        if reply is not None:
            await self._gateway.send(reply, silent=not sound, reply_to=previous.message_id)

        last_sound = self._clock() if sound else previous.last_sound
        self._remember(group, previous.message_id, text, last_sound)
        if changed:
            return "edited"
        return "unchanged" if reply is None else "reminded"

    def _overdue(self, group: AlertGroup, previous: _Posted) -> tuple[Alert, ...]:
        """Return the critical alerts that are due for a reminder."""
        last_sound = previous.last_sound
        if last_sound is not None and self._clock() - last_sound < self._remind_interval:
            return ()
        return _critical(group.firing)

    def _remember(
        self,
        group: AlertGroup,
        message_id: int,
        text: str,
        last_sound: float | None,
    ) -> None:
        self._posted[group.key] = _Posted(
            message_id=message_id,
            text=text,
            status=group.status,
            firing=frozenset(alert.identity for alert in group.firing),
            last_sound=last_sound,
        )
        self._posted.move_to_end(group.key)
        if len(self._posted) > self._max_groups:
            self._posted.popitem(last=False)
