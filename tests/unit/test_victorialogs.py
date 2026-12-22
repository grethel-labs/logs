from datetime import UTC, datetime

from logs_service.contract import Count, Filters, Query
from logs_service.victorialogs import entry_from_row, expression

START = datetime(2026, 12, 21, tzinfo=UTC)
END = datetime(2026, 12, 22, tzinfo=UTC)


def test_every_value_is_one_quoted_string() -> None:
    hostile = 'a" OR * | delete "b\\'
    query = Query(START, END, Filters(host=(hostile,), text=hostile), 10)
    built = expression(query.start, query.end, query.filters)
    quoted = '"a\\" OR * | delete \\"b\\\\"'
    assert f'"host.name":={quoted}' in built
    assert f"_msg:{quoted}" in built
    # Outside the quoted strings there is no pipe and no wildcard.
    rest = built.replace(quoted, "")
    assert "|" not in rest
    assert "*" not in rest


def test_type_of_lines_without_one() -> None:
    built = expression(START, END, Filters(type=("service.log",)))
    assert '"opstend.type":=""' in built


def test_count_is_a_dataclass_of_values() -> None:
    assert Count(START, END, Filters(), "type", None).by == "type"


def test_entry_from_otlp_row() -> None:
    entry = entry_from_row(
        {
            "_msg": "m",
            "_time": "2026-12-22T10:00:00Z",
            "_stream": "{}",
            "_stream_id": "1",
            "host.name": "h",
            "service.name": "s",
            "severity_number": "18",
            "severity_text": "Error2",
            "user.name": "u",
        }
    )
    assert entry == {
        "time": "2026-12-22T10:00:00Z",
        "host": "h",
        "service": "s",
        "type": "service.log",
        "level": "critical",
        "text": "m",
        "fields": {"user.name": "u"},
    }


def test_entry_from_syslog_row() -> None:
    entry = entry_from_row(
        {
            "_msg": "m",
            "_time": "2026-12-22T10:00:00Z",
            "hostname": "router",
            "app_name": "dropbear",
            "severity": "4",
            "level": "warning",
            "format": "rfc3164",
            "priority": "12",
            "facility": "1",
            "facility_keyword": "user",
            "source.address": "192.0.2.7",
        }
    )
    assert entry["host"] == "router"
    assert entry["service"] == "dropbear"
    assert entry["level"] == "warning"
    assert entry["fields"] == {"facility_keyword": "user", "source.address": "192.0.2.7"}
