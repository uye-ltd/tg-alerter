from datetime import UTC, datetime

from app.services.alerts import Alert, AlertGroup
from app.services.rendering import MESSAGE_LIMIT, render


def alert(number: int = 0, labels: dict[str, str] | None = None) -> Alert:
    return Alert(
        status="firing",
        labels={"alertname": "<A&B>", **(labels or {})},
        annotations={"summary": "x" * 1000, "description": "y" * 1000},
        starts_at=datetime(2026, 1, 1, tzinfo=UTC),
        url='https://grafana.example.com/?a=1&b="2"',
        fingerprint=str(number),
    )


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_html_is_escaped_and_fields_are_truncated() -> None:
    text = render(AlertGroup(key="k", status="firing", alerts=(alert(labels={"team": "<ops>"}),)))

    assert "&lt;A&amp;B&gt;" in text
    assert "team=&lt;ops&gt;" in text
    assert 'href="https://grafana.example.com/?a=1&amp;b=&quot;2&quot;"' in text
    assert "x" * 299 + "…" in text


def test_long_groups_stay_within_the_limit_and_count_the_rest() -> None:
    alerts = tuple(alert(number) for number in range(20))

    text = render(AlertGroup(key="k", status="firing", alerts=alerts, truncated=5))

    assert units(text) <= MESSAGE_LIMIT
    assert "FIRING</b> (20)" in text
    assert "… and " in text
    assert text.endswith("more alerts")


def test_an_oversized_alert_keeps_only_its_title() -> None:
    labels = {f"l{number}": "&" * 200 for number in range(20)}

    text = render(AlertGroup(key="k", status="firing", alerts=(alert(labels=labels),)))

    assert units(text) <= MESSAGE_LIMIT
    assert "&lt;A&amp;B&gt;" in text
    assert "Started" not in text


def test_many_labels_are_counted_and_unsafe_links_dropped() -> None:
    labels = {f"l{number:02}": "v" for number in range(14)}
    plain = Alert(
        status="resolved",
        labels=labels,
        annotations={},
        starts_at=datetime(2026, 1, 1, tzinfo=UTC),
        url="javascript:alert(1)",
    )

    text = render(AlertGroup(key="k", status="resolved", alerts=(plain,)))

    assert "2 more labels" in text
    assert "<s><b>Alert</b></s> resolved" in text
    assert "href" not in text
