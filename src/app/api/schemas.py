from pydantic import AwareDatetime, BaseModel, Field

from app.services.alerts import Alert, AlertGroup, AlertStatus


class GrafanaAlert(BaseModel):
    """One entry of the `alerts` array; unknown fields are ignored."""

    status: AlertStatus
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    starts_at: AwareDatetime = Field(alias="startsAt")
    generator_url: str = Field(default="", alias="generatorURL")
    dashboard_url: str = Field(default="", alias="dashboardURL")
    panel_url: str = Field(default="", alias="panelURL")
    fingerprint: str = ""

    def to_alert(self) -> Alert:
        """Convert to the service type, preferring the most specific link."""
        return Alert(
            status=self.status,
            labels=self.labels,
            annotations=self.annotations,
            starts_at=self.starts_at,
            url=self.panel_url or self.dashboard_url or self.generator_url,
            fingerprint=self.fingerprint,
        )


class GrafanaWebhook(BaseModel):
    """Grafana unified alerting webhook body; unknown fields are ignored."""

    group_key: str = Field(alias="groupKey", min_length=1)
    status: AlertStatus
    alerts: list[GrafanaAlert] = Field(min_length=1)
    truncated_alerts: int = Field(default=0, alias="truncatedAlerts", ge=0)

    def to_group(self) -> AlertGroup:
        """Convert to the service type."""
        return AlertGroup(
            key=self.group_key,
            status=self.status,
            alerts=tuple(alert.to_alert() for alert in self.alerts),
            truncated=self.truncated_alerts,
        )
