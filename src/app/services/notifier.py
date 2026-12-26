import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, Literal, Protocol, final

import structlog

from app.services.alerts import Alert, AlertGroup
from app.services.errors import EditRejectedError, ServiceError
from app.services.marks import Marks
from app.services.rendering import render, render_resolved, render_update

MAX_GROUPS: Final[int] = 1000

type Delivery = Literal["sent", "edited", "reminded", "unchanged"]


class MessageGateway(Protocol):
    """Send and edit HTML messages in the alert chat."""

    async def send(
        self,
        text: str,
        *,
        silent: bool,
        buttons: bool = False,
        reply_to: int | None = None,
    ) -> int:
        """Post a message, optionally with action buttons or as a reply, and return its ID."""
        ...

    async def edit(self, message_id: int, text: str, *, buttons: bool) -> None:
        """Replace the text of an earlier message and show or remove its buttons."""
        ...


@final
@dataclass(frozen=True)
class PostedMessage:
    """What the chat shows for one alert group."""

    message_id: int
    # None while an unfinished delivery leaves the shown text uncertain.
    text: str | None
    # Wall-clock time of the last delivery with sound.
    last_sound: float | None
    # The last group that was delivered completely.
    group: AlertGroup
    # A newer group whose delivery has not finished; the chat may already show it.
    pending: AlertGroup | None = None
    marks: Marks = field(default_factory=Marks)


class DeliveryStore(Protocol):
    """Keep posted messages across restarts; failures are handled by the implementation."""

    def load(self) -> Sequence[PostedMessage]:
        """Return the stored records, the least recently saved first."""
        ...

    def save(self, posted: PostedMessage) -> None:
        """Insert or replace the record of a group and mark it most recent."""
        ...

    def delete(self, key: str) -> None:
        """Remove the record of a group."""
        ...


def _audible(alerts: tuple[Alert, ...], marks: Marks) -> tuple[Alert, ...]:
    """Select the alerts that may notify with sound."""
    return tuple(alert for alert in alerts if alert.is_critical and not marks.is_muted(alert))


@final
class AlertNotifier:
    """Keep one Telegram message per alert group, remembered across restarts if stored."""

    def __init__(
        self,
        gateway: MessageGateway,
        remind_interval: float,
        max_groups: int = MAX_GROUPS,
        clock: Callable[[], float] = time.time,
        store: DeliveryStore | None = None,
    ) -> None:
        self._gateway = gateway
        self._remind_interval = remind_interval
        self._max_groups = max_groups
        self._clock = clock
        self._store = store
        # The working copy, least recently used first.
        self._posted: OrderedDict[str, PostedMessage] = OrderedDict()
        # One chat shares one rate limit, so deliveries are serialised.
        self._lock = asyncio.Lock()

    def restore(self) -> None:
        """Load the stored messages; call before the first notification."""
        if self._store is None:
            return
        for posted in self._store.load():
            self._posted[posted.group.key] = posted
        self._evict()

    async def notify(self, group: AlertGroup) -> Delivery:
        """Bring the chat up to date with a group; only critical alerts notify with sound."""
        async with self._lock:
            previous = self._posted.get(group.key)
            marks = Marks() if previous is None else previous.marks.current(group, self._clock())
            # A group that fires again after resolving is a new incident and needs a new message.
            if previous is None or (
                previous.group.status == "resolved" and group.status == "firing"
            ):
                return await self._post(group, marks, sound=bool(_audible(group.firing, marks)))
            return await self._update(group, marks, previous)

    async def mark(self, message_id: int, change: Callable[[Marks, AlertGroup], Marks]) -> bool:
        """Change the marks of the firing group under a message; tell whether there is one."""
        async with self._lock:
            posted = next(
                (posted for posted in self._posted.values() if posted.message_id == message_id),
                None,
            )
            if posted is None:
                return False
            group = posted.pending or posted.group
            if not group.firing:
                return False

            marks = change(posted.marks.current(group, self._clock()), group)
            text = render(group, marks)
            if text == posted.text:
                self._keep(replace(posted, marks=marks))
                return True

            # The marks count even if the edit fails; the next notification then edits again.
            self._keep(replace(posted, text=None, marks=marks))
            try:
                await self._gateway.edit(message_id, text, buttons=True)
            except ServiceError as error:
                structlog.get_logger().warning("mark_edit_failed", reason=type(error).__name__)
            else:
                self._keep(replace(posted, text=text, marks=marks))
            return True

    async def _post(
        self,
        group: AlertGroup,
        marks: Marks,
        *,
        sound: bool,
        last_sound: float | None = None,
    ) -> Delivery:
        text = render(group, marks)
        message_id = await self._gateway.send(text, silent=not sound, buttons=bool(group.firing))
        self._keep(
            PostedMessage(
                message_id=message_id,
                text=text,
                last_sound=self._clock() if sound else last_sound,
                group=group,
                marks=marks,
            )
        )
        return "sent"

    async def _update(self, group: AlertGroup, marks: Marks, previous: PostedMessage) -> Delivery:
        """Edit the message and reply to it, because Telegram does not notify about edits."""
        text = render(group, marks)
        firing = {alert.identity for alert in previous.group.firing}
        joined = tuple(alert for alert in group.firing if alert.identity not in firing)
        audible = _audible(joined, marks)
        # The sound of a new critical alert makes a reminder redundant.
        overdue = () if audible else self._overdue(group, marks, previous)
        sound = bool(audible or overdue)

        reply = None
        if joined or overdue:
            reply = render_update(joined, overdue)
        elif previous.group.status == "firing" and group.status == "resolved":
            reply = render_resolved(group)

        changed = bool(joined) or text != previous.text
        if changed:
            # If the edit or the reply fails, the next notification must edit again.
            self._keep(replace(previous, text=None, pending=group, marks=marks))
            try:
                await self._gateway.edit(previous.message_id, text, buttons=bool(group.firing))
            except EditRejectedError:
                return await self._post(group, marks, sound=sound, last_sound=previous.last_sound)
        if reply is not None:
            await self._gateway.send(reply, silent=not sound, reply_to=previous.message_id)

        self._keep(
            PostedMessage(
                message_id=previous.message_id,
                text=text,
                last_sound=self._clock() if sound else previous.last_sound,
                group=group,
                marks=marks,
            )
        )
        if changed:
            return "edited"
        return "unchanged" if reply is None else "reminded"

    def _overdue(
        self,
        group: AlertGroup,
        marks: Marks,
        previous: PostedMessage,
    ) -> tuple[Alert, ...]:
        """Return the critical alerts that are due for a reminder."""
        last_sound = previous.last_sound
        if last_sound is not None and self._clock() - last_sound < self._remind_interval:
            return ()
        return tuple(alert for alert in _audible(group.firing, marks) if not marks.is_taken(alert))

    def _keep(self, posted: PostedMessage) -> None:
        key = posted.group.key
        self._posted[key] = posted
        self._posted.move_to_end(key)
        if self._store is not None:
            self._store.save(posted)
        self._evict()

    def _evict(self) -> None:
        while len(self._posted) > self._max_groups:
            key, _ = self._posted.popitem(last=False)
            if self._store is not None:
                self._store.delete(key)
