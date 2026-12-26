from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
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
    ends_at: datetime | None = None
    # Candidate links, the preferred one first.
    links: tuple[str, ...] = ()
    fingerprint: str = ""

    @property
    def identity(self) -> str:
        """Identify the alert across notifications."""
        return self.fingerprint or repr(sorted(self.labels.items()))

    @property
    def is_critical(self) -> bool:
        """Tell whether the alert may notify with sound."""
        return self.labels.get("severity", "").strip().lower() == "critical"


@final
@dataclass(frozen=True)
class AlertGroup:
    """Alerts that share one Telegram message."""

    key: str
    status: AlertStatus
    alerts: tuple[Alert, ...]
    truncated: int = 0

    @property
    def firing(self) -> tuple[Alert, ...]:
        """Return the firing alerts; a resolved group has none."""
        if self.status == "resolved":
            return ()
        return tuple(alert for alert in self.alerts if alert.status == "firing")


def duration(alerts: tuple[Alert, ...]) -> timedelta | None:
    """Measure from the first start to the last end, if the end times make sense."""
    ends = [alert.ends_at for alert in alerts if alert.ends_at is not None]
    if not ends:
        return None
    elapsed = max(ends) - min(alert.starts_at for alert in alerts)
    return elapsed if elapsed > timedelta(0) else None
