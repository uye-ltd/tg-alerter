import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from typing import Final, Literal, Protocol, final

from app.services.alerts import AlertGroup, AlertStatus
from app.services.errors import EditRejectedError
from app.services.rendering import render

MAX_GROUPS: Final[int] = 1000

type Delivery = Literal["sent", "edited", "unchanged"]


class MessageGateway(Protocol):
    """Send and edit HTML messages in the alert chat."""

    async def send(self, text: str) -> int:
        """Post a message and return its ID."""
        ...

    async def edit(self, message_id: int, text: str) -> None:
        """Replace the text of an earlier message."""
        ...


@final
@dataclass(frozen=True)
class _Posted:
    message_id: int
    text: str
    status: AlertStatus


@final
class AlertNotifier:
    """Keep one Telegram message per alert group, remembered in process memory."""

    def __init__(self, gateway: MessageGateway, max_groups: int = MAX_GROUPS) -> None:
        self._gateway = gateway
        self._max_groups = max_groups
        self._posted: OrderedDict[str, _Posted] = OrderedDict()
        # One chat shares one rate limit, so deliveries are serialised.
        self._lock = asyncio.Lock()

    async def notify(self, group: AlertGroup) -> Delivery:
        """Send, edit or skip the message that represents a group."""
        text = render(group)

        async with self._lock:
            previous = self._posted.get(group.key)
            if previous is not None:
                if previous.text == text:
                    self._posted.move_to_end(group.key)
                    return "unchanged"
                # A group that fires again after resolving is a new incident and must notify.
                if not (previous.status == "resolved" and group.status == "firing"):
                    try:
                        await self._gateway.edit(previous.message_id, text)
                    except EditRejectedError:
                        pass
                    else:
                        self._remember(group, previous.message_id, text)
                        return "edited"

            message_id = await self._gateway.send(text)
            self._remember(group, message_id, text)
            return "sent"

    def _remember(self, group: AlertGroup, message_id: int, text: str) -> None:
        self._posted[group.key] = _Posted(message_id, text, group.status)
        self._posted.move_to_end(group.key)
        if len(self._posted) > self._max_groups:
            self._posted.popitem(last=False)
