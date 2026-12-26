# Core

- `src/app/core/` holds logging (`logging.py`), Prometheus metrics (`metrics.py`), and optional OpenTelemetry tracing (`telemetry.py`). It imports no other application layer except configuration.
- Logs go to stdout; the production image runs one process.
- Keep tracer providers scoped to the application.
- `URL_LOGGERS` in `logging.py` keeps HTTP client loggers that record URLs at warnings; add a new client's logger there.
- Ruff `banned-api` allows `logging.basicConfig`, `structlog.configure` and `logging.getLogger` only in `logging.py`; elsewhere use `structlog.get_logger()`.
- See [observability](../../../observability.md).
