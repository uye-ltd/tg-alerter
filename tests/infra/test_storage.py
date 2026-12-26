import json
import sqlite3
import stat
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.infra.storage import SqliteDeliveryStore, encode
from app.services.alerts import Alert, AlertGroup
from app.services.errors import DeliveryError
from app.services.marks import Marks
from app.services.notifier import PostedMessage
from app.services.presses import HOUR, ButtonPresses
from tests.services.test_notifier import INTERVAL, Chat, alert, group, of

opened: list[SqliteDeliveryStore] = []


@pytest.fixture(autouse=True)
def close_stores() -> Iterator[None]:
    yield
    while opened:
        opened.pop().close()


def open_store(path: Path) -> SqliteDeliveryStore:
    opened.append(SqliteDeliveryStore(path))
    return opened[-1]


def restarted(path: Path, before: Chat | None = None, max_groups: int = 10) -> Chat:
    """Start a chat on the database, continuing the messages and clock of an earlier one."""
    chat = Chat(max_groups, open_store(path))
    if before is not None:
        chat.now = before.now
        chat.gateway.sent = before.gateway.sent
    chat.notifier.restore()
    return chat


def keys(path: Path) -> list[str]:
    return [posted.group.key for posted in open_store(path).load()]


def moved_aside(directory: Path) -> list[Path]:
    return list(directory.glob("**/*.corrupt"))


def record(key: str = "a") -> PostedMessage:
    return PostedMessage(message_id=1, text="t", last_sound=None, group=group(key=key))


def test_records_round_trip_in_a_private_file(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    full = Alert(
        status="resolved",
        labels={"alertname": "A\ud800"},
        annotations={"summary": "s"},
        starts_at=datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=2))),
        ends_at=datetime(2026, 1, 2, tzinfo=UTC),
        links=("", "https://example.com/"),
        fingerprint="f",
    )
    posted = PostedMessage(
        message_id=7,
        text=None,
        last_sound=1.5,
        group=AlertGroup(key="k\ud800", status="resolved", alerts=(full,), truncated=2),
        pending=group("resolved", key="k\ud800"),
        marks=Marks(taken_by="Ann \ud800", taken=frozenset({"f", "g"}), muted={"f": 2.5}),
    )
    store = open_store(path)

    store.save(posted)
    store.close()

    assert open_store(path).load() == [posted]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


async def test_resolve_after_a_restart_edits_the_old_message(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    first = restarted(path)
    await first.notifier.notify(group())

    second = restarted(path, first)

    assert await second.notifier.notify(group("resolved")) == "edited"
    assert second.gateway.edited[0][0] == 1
    assert (second.last.reply_to, second.last.silent) == (1, True)


async def test_reminder_timing_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    firing = of(alert(critical=True))
    first = restarted(path)
    await first.notifier.notify(firing)
    first.now += INTERVAL - 1

    second = restarted(path, first)

    assert await second.notifier.notify(firing) == "unchanged"
    second.now += 1
    assert await second.notifier.notify(firing) == "reminded"


async def test_marks_survive_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    taken, muted = of(alert(critical=True)), of(alert(critical=True), key="b")
    first = restarted(path)
    await first.notifier.notify(taken)
    await first.notifier.notify(muted)
    presses = ButtonPresses(first.notifier, UTC, clock=lambda: first.now)
    await presses.press(1, "ack", "Ann")
    await presses.press(2, "mute:1h", "Ann")

    second = restarted(path, first)
    second.now += HOUR - 1
    assert await second.notifier.notify(taken) == "unchanged"
    assert await second.notifier.notify(muted) == "unchanged"

    second.now += 1
    assert await second.notifier.notify(taken) == "unchanged"
    assert await second.notifier.notify(muted) == "edited"
    assert "Still firing" in second.last.text


async def test_interrupted_delivery_is_repeated_after_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    joined = of(alert("A"), alert("B", critical=True))
    first = restarted(path)
    await first.notifier.notify(group())
    first.gateway.send_error = DeliveryError("down")
    with pytest.raises(DeliveryError):
        await first.notifier.notify(joined)
    first.gateway.send_error = None

    second = restarted(path, first)

    assert await second.notifier.notify(joined) == "edited"
    assert len(second.gateway.edited) == 1
    assert "New: <b>B</b>" in second.last.text


async def test_recency_order_and_eviction_survive_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    first = restarted(path, max_groups=2)
    for key in ("a", "b", "a", "c"):
        await first.notifier.notify(group(key=key))
    assert keys(path) == ["a", "c"]

    second = restarted(path, first, max_groups=2)
    await second.notifier.notify(group(key="d"))

    assert keys(path) == ["c", "d"]


async def test_a_smaller_limit_trims_the_database(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    store = open_store(path)
    for key in ("a", "b", "c"):
        store.save(record(key))

    restarted(path, max_groups=1)

    assert keys(path) == ["c"]


@pytest.mark.parametrize(
    "spoil",
    [
        lambda data: "not json",
        lambda data: b"\xff",
        lambda data: "[]",
        lambda data: json.dumps({"message_id": 1}),
        lambda data: json.dumps(data | {"message_id": "1"}),
        lambda data: json.dumps(data | {"group": data["group"] | {"status": "other"}}),
    ],
)
def test_undecodable_records_are_skipped(
    tmp_path: Path,
    spoil: Callable[[dict[str, dict[str, object]]], str | bytes],
) -> None:
    path = tmp_path / "state.db"
    store = open_store(path)
    store.save(record("bad"))
    store.save(record("good"))
    store.close()
    with closing(sqlite3.connect(path, autocommit=True)) as database:
        database.execute(
            "UPDATE delivery SET document = ? WHERE position = 1",
            (spoil(json.loads(encode(record("bad")))),),
        )

    with capture_logs() as logs:
        assert keys(path) == ["good"]

    assert [log["event"] for log in logs] == ["state_record_skipped"]


def test_records_from_before_the_buttons_are_loaded(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    store = open_store(path)
    store.save(record())
    store.close()
    document = json.loads(encode(record()))
    del document["marks"], document["pending"]
    with closing(sqlite3.connect(path, autocommit=True)) as database:
        database.execute("UPDATE delivery SET document = ?", (json.dumps(document),))

    assert open_store(path).load() == [record()]


def test_unknown_fields_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    store = open_store(path)
    store.save(record())
    store.close()
    with closing(sqlite3.connect(path, autocommit=True)) as database:
        document = json.loads(encode(record())) | {"added_later": True}
        database.execute("UPDATE delivery SET document = ?", (json.dumps(document),))

    assert open_store(path).load() == [record()]


@pytest.mark.parametrize("during", ["load", "save"])
def test_corrupt_database_is_replaced(tmp_path: Path, during: str) -> None:
    path = tmp_path / "state.db"
    path.write_bytes(b"not a database " * 100)
    store = open_store(path)

    with capture_logs() as logs:
        if during == "load":
            assert store.load() == []
        store.save(record())

    assert store.load() == [record()]
    assert (tmp_path / "state.db.corrupt").read_bytes().startswith(b"not a database")
    assert [log["event"] for log in logs] == ["state_database_replaced"]


@pytest.mark.parametrize("name", ["missing/state.db", "."])
async def test_unusable_path_keeps_the_service_in_memory(tmp_path: Path, name: str) -> None:
    with capture_logs() as logs:
        chat = restarted(tmp_path / name)
        assert await chat.notifier.notify(group()) == "sent"
        assert await chat.notifier.notify(group()) == "unchanged"

    assert {log["event"] for log in logs} == {"state_store_failed"}
    assert all(set(log) == {"event", "log_level", "operation", "reason"} for log in logs)
    assert moved_aside(tmp_path) == []


def test_persistence_resumes_when_the_path_becomes_usable(tmp_path: Path) -> None:
    path = tmp_path / "later" / "state.db"
    store = open_store(path)
    store.save(record("lost"))

    path.parent.mkdir()
    store.save(record("kept"))

    assert keys(path) == ["kept"]


def test_newer_schema_is_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path, autocommit=True)) as database:
        database.execute("PRAGMA user_version = 2")
    content = path.read_bytes()
    store = open_store(path)

    store.save(replace(record(), message_id=2))

    assert store.load() == []
    assert path.read_bytes() == content
