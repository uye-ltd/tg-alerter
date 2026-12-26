from typing import Final

from prometheus_client import Counter

ALERTS_RECEIVED: Final[Counter] = Counter(
    "tg_alerter_alerts_received_total",
    "Alerts received from Grafana by status",
    ["status"],
)
MESSAGES: Final[Counter] = Counter(
    "tg_alerter_messages_total",
    "Authenticated requests to POST /messages by outcome",
    ["outcome"],
)
TELEGRAM_MESSAGES: Final[Counter] = Counter(
    "tg_alerter_telegram_messages_total",
    "Telegram messages by outcome",
    ["outcome"],
)
HEARTBEATS: Final[Counter] = Counter(
    "tg_alerter_heartbeats_total",
    "Authenticated heartbeats by outcome, while a monitor is configured",
    ["outcome"],
)

# Series that start at zero let increase() and rate() count the first event.
for _status in ("firing", "resolved"):
    ALERTS_RECEIVED.labels(status=_status)
for _outcome in ("sent", "edited", "reminded", "failed"):
    TELEGRAM_MESSAGES.labels(outcome=_outcome)
for _outcome in ("ok", "telegram_unavailable", "monitor_failed"):
    HEARTBEATS.labels(outcome=_outcome)
