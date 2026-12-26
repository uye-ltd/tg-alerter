from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Final

import pytest

from app.services.alerts import Alert, AlertGroup, AlertStatus
from app.services.marks import Marks
from app.services.rendering import MESSAGE_LIMIT, render, render_resolved, render_update

START: Final[datetime] = datetime(2026, 1, 1, tzinfo=UTC)
START_TAG: Final[str] = '<tg-time unix="1767225600" format="dt">2026-01-01 00:00 UTC</tg-time>'


def alert(
    name: str = "EndpointDown",
    summary: str = "Probe cast is failing",
    labels: Mapping[str, str] | None = None,
    description: str = "",
    fingerprint: str = "",
) -> Alert:
    return Alert(
        status="firing",
        labels={"alertname": name, **(labels or {})},
        annotations={"summary": summary, "description": description},
        starts_at=START,
        fingerprint=fingerprint,
    )


def resolved(alert: Alert, lasted: timedelta | None = None) -> Alert:
    ends_at = None if lasted is None else alert.starts_at + lasted
    return replace(alert, status="resolved", ends_at=ends_at)


def group(*alerts: Alert, status: AlertStatus = "firing", truncated: int = 0) -> AlertGroup:
    return AlertGroup(key="k", status=status, alerts=alerts, truncated=truncated)


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_single_alert_is_named_once_and_hides_service_labels() -> None:
    labels = {
        "severity": "Critical",
        "cluster": "c",
        "grafana_folder": "f",
        "__alert_rule_uid__": "u",
        "instance": "cast",
    }

    text = render(group(alert(labels=labels, description="Details")))

    assert text.splitlines() == [
        "🔴 <b>EndpointDown</b> — Probe cast is failing",
        "Details",
        "• <code>instance=cast</code>",
        f"Started: {START_TAG}",
    ]


def test_group_header_counts_alerts_and_blocks_omit_the_shared_name() -> None:
    critical = {"severity": "critical"}
    alerts = (
        resolved(alert(summary="gone"), timedelta(hours=2, minutes=5)),
        alert(summary="minor"),
        alert(summary="major", labels=critical),
        alert(summary="", labels=critical, fingerprint="f"),
    )

    text = render(group(*alerts))

    headlines = [part.splitlines()[0] for part in text.split("\n\n")]
    assert headlines == [
        "🔴 <b>EndpointDown</b> · 3 firing, 1 resolved",
        "🔴 major",
        "🔴 <b>EndpointDown</b>",
        "🟡 minor",
        "✅ <s>gone</s>",
    ]
    assert text.endswith(f"Started: {START_TAG}, lasted 2h 5m")


def test_different_names_are_listed_in_the_header_and_blocks() -> None:
    text = render(group(*(alert(name=name, fingerprint=name) for name in "ABCDE")))

    assert text.startswith("🟡 <b>A, B, C</b> and 2 more · 5 firing\n\n")
    assert "🟡 <b>E</b> — Probe cast is failing" in text


def test_resolved_group_header() -> None:
    alerts = [resolved(alert(fingerprint=name)) for name in "ab"]

    assert render(group(*alerts, status="resolved")).startswith(
        "✅ <b>EndpointDown</b> · 2 resolved\n\n"
    )


def test_html_is_escaped_and_fields_are_truncated() -> None:
    text = render(
        group(
            replace(
                alert("<A&B>", "line\nbreak " + "x" * 1000, {"team": "<ops>"}),
                links=('https://grafana.example.com/?a=1&b="2"',),
            )
        )
    )

    assert "&lt;A&amp;B&gt;" in text
    assert "team=&lt;ops&gt;" in text
    assert 'href="https://grafana.example.com/?a=1&amp;b=&quot;2&quot;"' in text
    assert "— line break " + "x" * 288 + "…\n" in text


def test_long_groups_stay_within_the_limit_and_count_the_rest() -> None:
    alerts = tuple(
        alert(summary="x" * 1000, description="y" * 1000, fingerprint=str(number))
        for number in range(40)
    )

    text = render(group(*alerts, truncated=5))

    assert units(text) <= MESSAGE_LIMIT
    assert "· 40 firing" in text
    shown = text.count("x" * 299 + "…")
    assert text.endswith(f"… and {45 - shown} more alerts")


@pytest.mark.parametrize("count", [1, 2])
def test_an_oversized_alert_keeps_only_its_headline(count: int) -> None:
    labels = {f"l{number}": "&" * 200 for number in range(20)}
    alerts = [alert(labels=labels, fingerprint=str(number)) for number in range(count)]

    text = render(group(*alerts))

    assert units(text) <= MESSAGE_LIMIT
    assert text.count("Probe cast is failing") == count
    assert "Started" not in text


def test_many_labels_are_counted_and_a_missing_name_is_replaced() -> None:
    text = render(group(alert(name="", labels={f"l{number:02}": "v" for number in range(14)})))

    assert "2 more labels" in text
    assert text.startswith("🟡 <b>Alert</b> — ")


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        (("", "https://a.example.com/d", "https://b.example.com"), "https://a.example.com/d"),
        (("http://grafana:3000/d", "http://10.0.0.1:3000/d"), "http://10.0.0.1:3000/d"),
        (("javascript:alert(1.5)", "http://prometheus:9090/graph?q=a.b"), None),
        (("http://[broken", "https://a.example.com/" + "x" * 500), None),
    ],
)
def test_the_first_link_with_a_public_host_is_shown(
    links: tuple[str, ...],
    expected: str | None,
) -> None:
    text = render(group(replace(alert(), links=links)))

    if expected is None:
        assert "href" not in text
    else:
        assert text.endswith(f'<a href="{expected}">Open details</a>')


def test_times_outside_the_telegram_range_are_unknown() -> None:
    early = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=2)))

    assert "Started: unknown" in render(group(replace(alert(), starts_at=early)))


@pytest.mark.parametrize(
    ("lasted", "expected"),
    [
        (timedelta(seconds=45), "✅ Resolved after 45s"),
        (timedelta(minutes=14, seconds=30), "✅ Resolved after 14m"),
        (timedelta(hours=2, minutes=5), "✅ Resolved after 2h 5m"),
        (timedelta(hours=2), "✅ Resolved after 2h"),
        (timedelta(days=3, hours=4, minutes=5), "✅ Resolved after 3d 4h"),
        (timedelta(days=3, minutes=5), "✅ Resolved after 3d"),
        (timedelta(days=-1), "✅ Resolved"),
        (None, "✅ Resolved"),
    ],
)
def test_resolved_reply_shows_a_sensible_duration(lasted: timedelta | None, expected: str) -> None:
    assert render_resolved(group(resolved(alert(), lasted), status="resolved")) == expected


def test_group_duration_spans_all_alerts() -> None:
    late = START + timedelta(hours=1)
    alerts = (
        resolved(alert(), timedelta(minutes=1)),
        resolved(replace(alert(), starts_at=late), timedelta(hours=1)),
    )

    assert render_resolved(group(*alerts, status="resolved")) == "✅ Resolved after 2h"


def test_update_reply_reminds_and_names_new_alerts() -> None:
    overdue = alert(labels={"severity": "critical"})
    later = replace(overdue, starts_at=START + timedelta(hours=1))

    text = render_update((alert(name="<Disk>", summary="Full & slow"),), (later, overdue))

    assert text.split("\n\n") == [
        f"🔴 Still firing: <b>EndpointDown</b>, since {START_TAG}",
        "🟡 New: <b>&lt;Disk&gt;</b> — Full &amp; slow",
    ]


def test_update_reply_stays_within_the_limit() -> None:
    joined = [alert(summary="&" * 300, fingerprint=str(number)) for number in range(9)]

    text = render_update(joined, ())

    assert units(text) <= MESSAGE_LIMIT
    assert text.endswith(f"… and {9 - text.count('New:')} more alerts")


@pytest.mark.parametrize("count", [1, 100])
def test_marks_fit_into_the_message_limit(count: int) -> None:
    alerts = [
        alert(name="&" * 200, summary="'" * 600, description="<" * 900, fingerprint=str(index))
        for index in range(count)
    ]
    firing = group(*alerts)
    marks = Marks().take(firing, '"' * 500).mute(firing, START.timestamp())

    text = render(firing, marks)

    assert units(text) <= MESSAGE_LIMIT
    assert text.splitlines()[1:3] == [
        f"👀 Taken by {'&quot;' * 63}…",
        f"🔇 Muted until {START_TAG}",
    ]


def test_different_mutes_show_the_earliest_end() -> None:
    first, second = alert(fingerprint="1"), alert(fingerprint="2")
    until = START.timestamp()
    marks = Marks(muted={"1": until + 60, "2": until, "gone": until - 60})

    assert f"\n🔇 Muted until {START_TAG}\n" in render(group(first, second), marks)
    assert "Muted" not in render(group(resolved(first), status="resolved"), marks)
