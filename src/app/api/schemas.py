from typing import cast

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
)

from app.services.alerts import Alert, AlertGroup, AlertStatus


class GrafanaAlert(BaseModel):
    """One entry of the `alerts` array; unknown fields are ignored."""

    status: AlertStatus
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    starts_at: AwareDatetime = Field(alias="startsAt")
    ends_at: AwareDatetime | None = Field(default=None, alias="endsAt")
    generator_url: str = Field(default="", alias="generatorURL")
    dashboard_url: str = Field(default="", alias="dashboardURL")
    panel_url: str = Field(default="", alias="panelURL")
    fingerprint: str = ""

    @field_validator("ends_at", mode="wrap")
    @classmethod
    def ignore_invalid_end(
        cls,
        value: object,
        handler: ValidatorFunctionWrapHandler,
    ) -> AwareDatetime | None:
        """Drop an unusable end time, which only affects the shown duration."""
        try:
            return cast("AwareDatetime | None", handler(value))
        except ValidationError:
            return None

    def to_alert(self) -> Alert:
        """Convert to the service type, ordering the links from the most specific one."""
        return Alert(
            status=self.status,
            labels=self.labels,
            annotations=self.annotations,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            links=(
                self.panel_url,
                self.dashboard_url,
                self.annotations.get("dashboard_url", ""),
                self.generator_url,
            ),
            fingerprint=self.fingerprint,
        )


class GrafanaWebhook(BaseModel):
    """Grafana or Alertmanager webhook body; unknown fields are ignored."""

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
