class ServiceError(Exception):
    """Base for every expected use-case failure."""


class DeliveryError(ServiceError):
    """Telegram did not accept a message; the caller should retry later."""

    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


class EditRejectedError(ServiceError):
    """Telegram refuses to edit this message, so retrying the edit cannot help."""


class MonitorError(ServiceError):
    """The heartbeat monitor did not accept a ping."""
