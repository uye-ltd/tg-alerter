from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, final

type AlertStatus = Literal["firing", "resolved"]


@final
@dataclass(frozen=True)
class Alert:
    """One alert instance of a group."""

    status: AlertStatus
    labels: Mapping[str, str]
    annotations: Mapping[str, str]
    starts_at: datetime
    url: str = ""
    fingerprint: str = ""


@final
@dataclass(frozen=True)
class AlertGroup:
    """Alerts that share one Telegram message."""

    key: str
    status: AlertStatus
    alerts: tuple[Alert, ...]
    truncated: int = 0
