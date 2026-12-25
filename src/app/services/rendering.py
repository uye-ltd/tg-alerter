import html
from datetime import UTC
from typing import Final

from app.services.alerts import Alert, AlertGroup

# Telegram's limit applies to the parsed text; measuring the markup as well stays below it.
MESSAGE_LIMIT: Final[int] = 4096
NAME_LIMIT: Final[int] = 100
SUMMARY_LIMIT: Final[int] = 300
DESCRIPTION_LIMIT: Final[int] = 600
LABEL_LIMIT: Final[int] = 100
MAX_LABELS: Final[int] = 12
URL_LIMIT: Final[int] = 500
# Room kept for the line that counts omitted alerts.
FOOTER_RESERVE: Final[int] = 64


def _length(text: str) -> int:
    """Measure text in UTF-16 code units, as Telegram does."""
    return len(text.encode("utf-16-le", errors="replace")) // 2


def _clean(text: str, limit: int) -> str:
    text = text.encode("utf-8", errors="replace").decode("utf-8").strip()
    if len(text) > limit:
        text = f"{text[: limit - 1]}…"
    return html.escape(text)


def _name(alert: Alert) -> str:
    return _clean(alert.labels.get("alertname") or "Alert", NAME_LIMIT)


def _title(alert: Alert) -> str:
    if alert.status == "resolved":
        return f"✅ <s><b>{_name(alert)}</b></s> resolved"
    return f"🔥 <b>{_name(alert)}</b>"


def _block(alert: Alert) -> str:
    lines = [_title(alert)]

    if summary := _clean(alert.annotations.get("summary", ""), SUMMARY_LIMIT):
        lines.append(f"<s>{summary}</s>" if alert.status == "resolved" else summary)
    if description := _clean(alert.annotations.get("description", ""), DESCRIPTION_LIMIT):
        lines.append(description)

    labels = sorted((key, value) for key, value in alert.labels.items() if key != "alertname")
    lines.extend(
        f"• <code>{_clean(f'{key}={value}', LABEL_LIMIT)}</code>"
        for key, value in labels[:MAX_LABELS]
    )
    if len(labels) > MAX_LABELS:
        lines.append(f"• … {len(labels) - MAX_LABELS} more labels")

    lines.append(f"Started: {alert.starts_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC")
    if alert.url.startswith(("http://", "https://")) and len(alert.url) <= URL_LIMIT:
        lines.append(f'<a href="{html.escape(alert.url)}">Open in Grafana</a>')

    return "\n".join(lines)


def render(group: AlertGroup) -> str:
    """Format an alert group as one Telegram HTML message within the length limit."""
    alerts = sorted(
        group.alerts,
        key=lambda alert: (alert.status != "firing", alert.starts_at, alert.fingerprint),
    )
    if group.status == "resolved":
        parts = ["✅ <b>RESOLVED</b>"]
    else:
        firing = sum(alert.status == "firing" for alert in alerts)
        parts = [f"🔥 <b>FIRING</b> ({firing})"]

    shown = 0
    for alert in alerts:
        block = _block(alert)
        if _length("\n\n".join([*parts, block])) > MESSAGE_LIMIT - FOOTER_RESERVE:
            # A first block that cannot fit is reduced to its title.
            if shown:
                break
            block = _title(alert)
        parts.append(block)
        shown += 1

    omitted = len(alerts) - shown + group.truncated
    if omitted:
        parts.append(f"… and {omitted} more alerts")

    return "\n\n".join(parts)
