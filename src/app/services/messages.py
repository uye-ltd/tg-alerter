import asyncio
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from typing import Final, Literal, Protocol, final

from app.services.errors import DeliveryError

MAX_KEYS: Final[int] = 1000
# Telegram lets a bot post about this many messages a minute into one group.
MAX_PER_WINDOW: Final[int] = 20
WINDOW: Final[float] = 60.0

type Posting = Literal["sent", "duplicate"]


class NoteGateway(Protocol):
    """Send HTML messages to the chat."""

    async def send(self, text: str, *, silent: bool) -> int:
        """Post a message and return its ID."""
        ...


@final
@dataclass(frozen=True)
class Note:
    """One message of another service, all of it plain text."""

    key: str
    title: str
    text: str = ""
    url: str = ""
    silent: bool = False


def render_note(note: Note) -> str:
    """Format a note as Telegram HTML."""
    lines = [f"<b>{escape(note.title)}</b>"]
    if note.text:
        lines.append(escape(note.text))
    if note.url:
        lines.append(f'<a href="{escape(note.url)}">Open</a>')
    return "\n".join(lines)


@final
class NoteRelay:
    """Post each note once, remembering the latest keys in process memory."""

    def __init__(self, gateway: NoteGateway, clock: Callable[[], float] = time.monotonic) -> None:
        self._gateway = gateway
        self._clock = clock
        self._keys: OrderedDict[str, None] = OrderedDict()
        self._sent: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def post(self, note: Note) -> Posting:
        """Send a note, unless one with its key was sent.

        Raises:
            DeliveryError: Telegram did not accept it, or too many were sent lately.
        """
        async with self._lock:
            if note.key in self._keys:
                return "duplicate"

            now = self._clock()
            while self._sent and now - self._sent[0] >= WINDOW:
                self._sent.popleft()
            if len(self._sent) >= MAX_PER_WINDOW:
                raise DeliveryError("too many messages", self._sent[0] + WINDOW - now)

            await self._gateway.send(render_note(note), silent=note.silent)

            self._sent.append(now)
            self._keys[note.key] = None
            if len(self._keys) > MAX_KEYS:
                self._keys.popitem(last=False)
            return "sent"
