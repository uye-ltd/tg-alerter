import json
import logging
import subprocess
import sys

import pytest
import structlog
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from app.core.logging import configure_logging
from app.core.telemetry import configure_tracing


def test_json_logs_include_trace_context(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", "json")
    tracer = TracerProvider().get_tracer("test")

    with tracer.start_as_current_span("work") as span:
        structlog.get_logger("test").info("inside_span", answer=42)
    structlog.get_logger("test").info("outside_span")
    inside, outside = (json.loads(line) for line in capsys.readouterr().out.splitlines())

    assert inside["trace_id"] == format(span.get_span_context().trace_id, "032x")
    assert inside["answer"] == 42
    assert "trace_id" not in outside


def test_console_logs_are_readable(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", "console")
    logging.getLogger("stdlib").debug("from stdlib")
    assert "from stdlib" in capsys.readouterr().out


def test_metric_series_exist_before_the_first_event() -> None:
    code = (
        "import app.core.metrics, prometheus_client;"
        "print(prometheus_client.generate_latest().decode())"
    )

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )

    for status in ("firing", "resolved"):
        assert f'tg_alerter_alerts_received_total{{status="{status}"}} 0.0' in result.stdout
    for outcome in ("sent", "edited", "reminded", "failed"):
        assert f'tg_alerter_telegram_messages_total{{outcome="{outcome}"}} 0.0' in result.stdout
    for outcome in ("ok", "telegram_unavailable", "monitor_failed"):
        assert f'tg_alerter_heartbeats_total{{outcome="{outcome}"}} 0.0' in result.stdout


def test_tracing_is_optional() -> None:
    global_provider = trace.get_tracer_provider()

    assert configure_tracing(None, "test") is None
    provider = configure_tracing("http://127.0.0.1:4318/v1/traces", "test")

    assert isinstance(provider, TracerProvider)
    assert provider.resource.attributes["service.name"] == "test"
    assert trace.get_tracer_provider() is global_provider
    provider.shutdown()
