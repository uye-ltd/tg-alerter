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
