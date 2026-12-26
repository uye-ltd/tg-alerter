import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Final, final

import structlog

from app.services.alerts import Alert, AlertGroup, AlertStatus
from app.services.marks import Marks
from app.services.notifier import PostedMessage

SCHEMA_VERSION: Final[int] = 1
# Calls block the event loop, so another holder of the file is not waited for long.
BUSY_TIMEOUT: Final[float] = 0.5
FILE_MODE: Final[int] = 0o600
# Primary result codes SQLITE_CORRUPT and SQLITE_NOTADB.
CORRUPT_CODES: Final[frozenset[int]] = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


def _typed[T](value: object, kind: type[T]) -> T:
    if not isinstance(value, kind):
        raise TypeError("unexpected type in a stored record")
    return value


def _number(value: object) -> float:
    if not isinstance(value, int | float):
        raise TypeError("unexpected type in a stored record")
    return float(value)


def _strings(value: object) -> dict[str, str]:
    return {_typed(k, str): _typed(v, str) for k, v in _typed(value, dict).items()}


def _status(value: object) -> AlertStatus:
    if value == "firing":
        return "firing"
    if value == "resolved":
        return "resolved"
    raise ValueError("unknown status in a stored record")


def _moment(value: object) -> datetime:
    return datetime.fromisoformat(_typed(value, str))


def _encode_alert(alert: Alert) -> dict[str, object]:
    return {
        "status": alert.status,
        "labels": dict(alert.labels),
        "annotations": dict(alert.annotations),
        "starts_at": alert.starts_at.isoformat(),
        "ends_at": None if alert.ends_at is None else alert.ends_at.isoformat(),
        "links": list(alert.links),
        "fingerprint": alert.fingerprint,
    }


def _decode_alert(value: object) -> Alert:
    data = _typed(value, dict)
    return Alert(
        status=_status(data["status"]),
        labels=_strings(data["labels"]),
        annotations=_strings(data["annotations"]),
        starts_at=_moment(data["starts_at"]),
        ends_at=None if data["ends_at"] is None else _moment(data["ends_at"]),
        links=tuple(_typed(link, str) for link in _typed(data["links"], list)),
        fingerprint=_typed(data["fingerprint"], str),
    )


def _encode_group(group: AlertGroup) -> dict[str, object]:
    return {
        "key": group.key,
        "status": group.status,
        "alerts": [_encode_alert(alert) for alert in group.alerts],
        "truncated": group.truncated,
    }


def _decode_group(value: object) -> AlertGroup:
    data = _typed(value, dict)
    return AlertGroup(
        key=_typed(data["key"], str),
        status=_status(data["status"]),
        alerts=tuple(_decode_alert(alert) for alert in _typed(data["alerts"], list)),
        truncated=_typed(data["truncated"], int),
    )


def _encode_marks(marks: Marks) -> dict[str, object]:
    return {
        "taken_by": marks.taken_by,
        "taken": sorted(marks.taken),
        "muted": dict(marks.muted),
    }


def _decode_marks(value: object) -> Marks:
    data = _typed(value, dict)
    muted = _typed(data["muted"], dict)
    return Marks(
        taken_by=_typed(data["taken_by"], str),
        taken=frozenset(_typed(identity, str) for identity in _typed(data["taken"], list)),
        muted={_typed(identity, str): _number(until) for identity, until in muted.items()},
    )


def encode(posted: PostedMessage) -> str:
    """Serialise a record to ASCII JSON."""
    return json.dumps(
        {
            "message_id": posted.message_id,
            "text": posted.text,
            "last_sound": posted.last_sound,
            "group": _encode_group(posted.group),
            "pending": None if posted.pending is None else _encode_group(posted.pending),
            "marks": _encode_marks(posted.marks),
        }
    )


def decode(document: bytes) -> PostedMessage:
    """Read a record, ignoring unknown fields; raise when it cannot be understood."""
    data = _typed(json.loads(document), dict)
    last_sound = data["last_sound"]
    # Records written before the buttons have neither field.
    pending = data.get("pending")
    marks = data.get("marks")
    return PostedMessage(
        message_id=_typed(data["message_id"], int),
        text=None if data["text"] is None else _typed(data["text"], str),
        last_sound=None if last_sound is None else _number(last_sound),
        group=_decode_group(data["group"]),
        pending=None if pending is None else _decode_group(pending),
        marks=Marks() if marks is None else _decode_marks(marks),
    )


def _is_corrupt(error: sqlite3.DatabaseError) -> bool:
    # Extended result codes keep the primary code in the low byte.
    return getattr(error, "sqlite_errorcode", 0) & 0xFF in CORRUPT_CODES


@final
class SqliteDeliveryStore:
    """Keep delivery records in an SQLite file; failures are logged and never raised."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._connection: sqlite3.Connection | None = None

    def load(self) -> list[PostedMessage]:
        """Return the readable records, the least recently saved first."""
        # Read as bytes, so that one badly encoded row does not fail the whole query.
        rows = self._run(
            "load",
            lambda db: db.execute(
                "SELECT CAST(document AS BLOB) FROM delivery ORDER BY position"
            ).fetchall(),
        )
        records = []
        for (document,) in rows or []:
            try:
                records.append(decode(document))
            except (ValueError, TypeError, KeyError, RecursionError) as error:
                structlog.get_logger().warning("state_record_skipped", reason=type(error).__name__)
        return records

    def save(self, posted: PostedMessage) -> None:
        """Insert or replace the record of a group and mark it most recent."""
        # JSON escapes lone surrogates, which SQLite cannot bind.
        parameters = (json.dumps(posted.group.key), encode(posted))
        self._run(
            "save",
            lambda db: db.execute(
                "INSERT OR REPLACE INTO delivery (key, position, document) "
                "VALUES (?, (SELECT COALESCE(MAX(position), 0) + 1 FROM delivery), ?)",
                parameters,
            ),
        )

    def delete(self, key: str) -> None:
        """Remove the record of a group."""
        self._run(
            "delete",
            lambda db: db.execute("DELETE FROM delivery WHERE key = ?", (json.dumps(key),)),
        )

    def close(self) -> None:
        """Close the database; a later call opens it again."""
        if self._connection is not None:
            with suppress(sqlite3.Error):
                self._connection.close()
            self._connection = None

    def _run[T](self, operation: str, query: Callable[[sqlite3.Connection], T]) -> T | None:
        try:
            try:
                return query(self._open())
            except sqlite3.DatabaseError as error:
                if not _is_corrupt(error):
                    raise
                self._set_aside(error)
                return query(self._open())
        except (sqlite3.Error, OSError) as error:
            # The next call starts from a fresh connection.
            self.close()
            structlog.get_logger().warning(
                "state_store_failed",
                operation=operation,
                reason=type(error).__name__,
            )
            return None

    def _open(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection

        # Create the file before SQLite does, so that it is never readable by others.
        os.close(os.open(self._path, os.O_RDWR | os.O_CREAT, FILE_MODE))
        with suppress(PermissionError):
            self._path.chmod(FILE_MODE)

        # The default rollback journal needs no shared memory and stays beside the database.
        connection = sqlite3.connect(self._path, timeout=BUSY_TIMEOUT, autocommit=True)
        try:
            connection.execute("PRAGMA temp_store = MEMORY")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise sqlite3.NotSupportedError("the database has a newer schema")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS delivery "
                "(key TEXT PRIMARY KEY, position INTEGER NOT NULL, document TEXT NOT NULL)"
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except sqlite3.Error:
            connection.close()
            raise
        self._connection = connection
        return connection

    def _set_aside(self, error: sqlite3.DatabaseError) -> None:
        """Move a corrupt database out of the way, replacing an earlier one."""
        self.close()
        self._path.replace(self._path.with_name(f"{self._path.name}.corrupt"))
        # A journal of the old file must not be applied to the new one.
        self._path.with_name(f"{self._path.name}-journal").unlink(missing_ok=True)
        structlog.get_logger().warning("state_database_replaced", reason=type(error).__name__)
