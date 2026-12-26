import html
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import urlsplit

from app.services.alerts import Alert, AlertGroup, duration

# Telegram's limit applies to the parsed text; measuring the markup as well stays below it.
MESSAGE_LIMIT: Final[int] = 4096
NAME_LIMIT: Final[int] = 100
SUMMARY_LIMIT: Final[int] = 300
DESCRIPTION_LIMIT: Final[int] = 600
LABEL_LIMIT: Final[int] = 100
MAX_LABELS: Final[int] = 12
MAX_NAMES: Final[int] = 3
URL_LIMIT: Final[int] = 500
# Room kept for the line that counts omitted alerts.
FOOTER_RESERVE: Final[int] = 64
# Unix times that Telegram can show fit in a positive 32-bit integer.
MAX_UNIX_TIME: Final[int] = 2**31 - 1

HIDDEN_LABELS: Final[frozenset[str]] = frozenset(
    {"alertname", "severity", "cluster", "grafana_folder"}
)


def _length(text: str) -> int:
    """Measure text in UTF-16 code units, as Telegram does."""
    return len(text.encode("utf-16-le", errors="replace")) // 2


def _fits(parts: Iterable[str]) -> bool:
    return _length("\n\n".join(parts)) <= MESSAGE_LIMIT - FOOTER_RESERVE


def _clean(text: str, limit: int) -> str:
    text = text.encode("utf-8", errors="replace").decode("utf-8").strip()
    if len(text) > limit:
        text = f"{text[: limit - 1]}…"
    return html.escape(text)


def _clean_line(text: str, limit: int) -> str:
    return _clean(" ".join(text.split()), limit)


def _name(alert: Alert) -> str:
    return _clean_line(alert.labels.get("alertname", ""), NAME_LIMIT) or "Alert"


def _names(alerts: Iterable[Alert]) -> str:
    """List the distinct alert names in bold, counting those past the first few."""
    names = list(dict.fromkeys(_name(alert) for alert in alerts))
    text = f"<b>{', '.join(names[:MAX_NAMES])}</b>"
    if len(names) > MAX_NAMES:
        text += f" and {len(names) - MAX_NAMES} more"
    return text


def _icon(alerts: Iterable[Alert]) -> str:
    return "🔴" if any(alert.is_critical for alert in alerts) else "🟡"


def _time(moment: datetime) -> str:
    """Show a time in the reader's time zone, or in UTC where the client cannot."""
    unix = int(moment.timestamp())
    if not 0 < unix <= MAX_UNIX_TIME:
        return "unknown"
    text = f"{moment.astimezone(UTC):%Y-%m-%d %H:%M} UTC"
    return f'<tg-time unix="{unix}" format="dt">{text}</tg-time>'


def _duration(elapsed: timedelta) -> str:
    """Format a duration with its two largest units."""
    minutes, seconds = divmod(int(elapsed.total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    units = [(days, "d"), (hours, "h"), (minutes, "m")]
    while units and not units[0][0]:
        units.pop(0)
    return " ".join(f"{value}{unit}" for value, unit in units[:2] if value) or f"{seconds}s"


def _headline(alert: Alert, prefix: str = "", *, named: bool = True) -> str:
    """Describe an alert in one line; an unnamed one is described by its summary alone."""
    summary = _clean_line(alert.annotations.get("summary", ""), SUMMARY_LIMIT)
    name = f"<b>{_name(alert)}</b>" if named or not summary else ""
    text = " — ".join(part for part in (name, summary) if part)
    if alert.status == "resolved":
        return f"✅ <s>{text}</s>"
    return f"{_icon((alert,))} {prefix}{text}"


def _link(alert: Alert) -> str | None:
    """Pick the first link that can open outside the server network."""
    for url in alert.links:
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
        except ValueError:
            continue
        if parts.scheme in {"http", "https"} and "." in host.strip(".") and len(url) <= URL_LIMIT:
            return url
    return None


def _details(alert: Alert) -> str:
    lines = []
    if description := _clean(alert.annotations.get("description", ""), DESCRIPTION_LIMIT):
        lines.append(description)

    labels = sorted(
        (key, value)
        for key, value in alert.labels.items()
        if key not in HIDDEN_LABELS and not key.startswith("__")
    )
    lines.extend(
        f"• <code>{_clean(f'{key}={value}', LABEL_LIMIT)}</code>"
        for key, value in labels[:MAX_LABELS]
    )
    if len(labels) > MAX_LABELS:
        lines.append(f"• … {len(labels) - MAX_LABELS} more labels")

    started = f"Started: {_time(alert.starts_at)}"
    if alert.status == "resolved" and (elapsed := duration((alert,))):
        started += f", lasted {_duration(elapsed)}"
    lines.append(started)
    if url := _link(alert):
        lines.append(f'<a href="{html.escape(url)}">Open details</a>')

    return "\n".join(lines)


def _group_header(group: AlertGroup, alerts: Sequence[Alert]) -> str:
    firing = sum(alert.status == "firing" for alert in alerts)
    counts = ((firing, "firing"), (len(alerts) - firing, "resolved"))
    icon = "✅" if group.status == "resolved" else _icon(group.firing)
    summary = ", ".join(f"{count} {status}" for count, status in counts if count)
    return f"{icon} {_names(alerts)} · {summary}"


def _footer(omitted: int) -> list[str]:
    if not omitted:
        return []
    return [f"… and {omitted} more alert{'s' if omitted > 1 else ''}"]


def render(group: AlertGroup) -> str:
    """Format an alert group as one Telegram HTML message within the length limit."""
    alerts = sorted(
        group.alerts,
        key=lambda alert: (
            alert.status != "firing",
            not alert.is_critical,
            alert.starts_at,
            alert.identity,
        ),
    )
    if len(alerts) == 1 and not group.truncated:
        message = f"{_headline(alerts[0])}\n{_details(alerts[0])}"
        return message if _fits([message]) else _headline(alerts[0])

    named = len({_name(alert) for alert in alerts}) > 1
    parts = [_group_header(group, alerts)]
    for alert in alerts:
        headline = _headline(alert, named=named)
        block = f"{headline}\n{_details(alert)}"
        if _fits([*parts, block]):
            parts.append(block)
        elif _fits([*parts, headline]):
            parts.append(headline)
        else:
            break

    omitted = len(alerts) - (len(parts) - 1) + group.truncated
    return "\n\n".join([*parts, *_footer(omitted)])


def render_update(joined: Sequence[Alert], overdue: Sequence[Alert]) -> str:
    """Announce alerts that joined a group and remind about those that are still firing."""
    parts = []
    if overdue:
        since = _time(min(alert.starts_at for alert in overdue))
        parts.append(f"{_icon(overdue)} Still firing: {_names(overdue)}, since {since}")

    shown = 0
    for alert in sorted(joined, key=lambda alert: (not alert.is_critical, alert.starts_at)):
        line = _headline(alert, "New: ")
        if not _fits([*parts, line]):
            break
        parts.append(line)
        shown += 1

    return "\n\n".join([*parts, *_footer(len(joined) - shown)])


def render_resolved(group: AlertGroup) -> str:
    """Announce that a whole group resolved."""
    elapsed = duration(group.alerts)
    return f"✅ Resolved after {_duration(elapsed)}" if elapsed else "✅ Resolved"
