from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Self, final

from app.services.alerts import Alert, AlertGroup


@final
@dataclass(frozen=True)
class Marks:
    """What people decided about the alerts of one group with the buttons."""

    taken_by: str = ""
    # Identities of the acknowledged alerts.
    taken: frozenset[str] = frozenset()
    # Wall-clock end of the mute by alert identity.
    muted: Mapping[str, float] = field(default_factory=dict)

    def current(self, group: AlertGroup, now: float) -> Self:
        """Drop expired mutes and the acknowledgement of alerts that no longer fire."""
        taken = self.taken & {alert.identity for alert in group.firing}
        return replace(
            self,
            taken_by=self.taken_by if taken else "",
            taken=taken,
            muted={identity: until for identity, until in self.muted.items() if until > now},
        )

    def take(self, group: AlertGroup, name: str) -> Self:
        """Acknowledge the alerts that are firing now, replacing the earlier name."""
        taken = frozenset(alert.identity for alert in group.firing)
        return replace(self, taken_by=name, taken=taken)

    def mute(self, group: AlertGroup, until: float) -> Self:
        """Silence the alerts that are firing now, replacing their earlier mutes."""
        muted = dict.fromkeys((alert.identity for alert in group.firing), until)
        return replace(self, muted={**self.muted, **muted})

    def is_taken(self, alert: Alert) -> bool:
        """Tell whether somebody acknowledged the alert."""
        return alert.identity in self.taken

    def is_muted(self, alert: Alert) -> bool:
        """Tell whether the alert must stay silent."""
        return alert.identity in self.muted


NO_MARKS: Final[Marks] = Marks()
