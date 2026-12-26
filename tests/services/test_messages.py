from typing import final

import pytest

from app.services.errors import DeliveryError
from app.services.messages import MAX_KEYS, MAX_PER_WINDOW, WINDOW, Note, NoteRelay


@final
class Gateway:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str, *, silent: bool) -> int:
        self.sent.append(text)
        return len(self.sent)


async def test_too_many_in_a_minute_wait() -> None:
    now = [0.0]
    relay = NoteRelay(Gateway(), clock=lambda: now[0])
    for number in range(MAX_PER_WINDOW):
        await relay.post(Note(str(number), "t"))
    now[0] = 10.0

    with pytest.raises(DeliveryError) as caught:
        await relay.post(Note("more", "t"))

    assert caught.value.retry_after == WINDOW - 10.0
    assert await relay.post(Note("0", "t")) == "duplicate"
    now[0] = WINDOW
    assert await relay.post(Note("more", "t")) == "sent"


async def test_only_the_latest_keys_are_remembered() -> None:
    now = [0.0]
    relay = NoteRelay(Gateway(), clock=lambda: now[0])
    for number in range(MAX_KEYS + 1):
        now[0] += WINDOW
        await relay.post(Note(str(number), "t"))

    assert await relay.post(Note(str(MAX_KEYS), "t")) == "duplicate"
    now[0] += WINDOW
    assert await relay.post(Note("0", "t")) == "sent"
