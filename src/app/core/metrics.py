from typing import Final

from prometheus_client import Counter

ALERTS_RECEIVED: Final[Counter] = Counter(
    "tg_alerter_alerts_received_total",
    "Alerts received from Grafana by status",
    ["status"],
)
TELEGRAM_MESSAGES: Final[Counter] = Counter(
    "tg_alerter_telegram_messages_total",
    "Telegram messages by outcome",
    ["outcome"],
)

# Series that start at zero let increase() and rate() count the first event.
for _status in ("firing", "resolved"):
    ALERTS_RECEIVED.labels(status=_status)
for _outcome in ("sent", "edited", "reminded", "failed"):
    TELEGRAM_MESSAGES.labels(outcome=_outcome)
