import json
import logging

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


def test_tracing_is_optional() -> None:
    global_provider = trace.get_tracer_provider()

    assert configure_tracing(None, "test") is None
    provider = configure_tracing("http://127.0.0.1:4318/v1/traces", "test")

    assert isinstance(provider, TracerProvider)
    assert provider.resource.attributes["service.name"] == "test"
    assert trace.get_tracer_provider() is global_provider
    provider.shutdown()
