from datetime import UTC, datetime

import pytest

from logs_service.contract import (
    ContractError,
    parse_count,
    parse_line,
    parse_query,
)

WINDOW = {"from": "2026-12-22T00:00:00+01:00", "to": "2026-12-23T00:00:00+01:00"}
NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)


def test_query_takes_values_and_lists() -> None:
    query = parse_query({**WINDOW, "filters": {"host": "a", "level": ["error", "critical"]}})
    assert query.filters.host == ("a",)
    assert query.filters.level == ("error", "critical")
    assert query.start == datetime(2026, 12, 21, 23, tzinfo=UTC)
    assert query.limit == 100


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"from": "2026-12-22T00:00:00", "to": WINDOW["to"]},
        {"from": WINDOW["to"], "to": WINDOW["from"]},
        {**WINDOW, "limit": 0},
        {**WINDOW, "limit": 1001},
        {**WINDOW, "limit": True},
        {**WINDOW, "query": "*"},
        {**WINDOW, "filters": {"_msg": "x"}},
        {**WINDOW, "filters": {"host": ""}},
        {**WINDOW, "filters": {"host": 3}},
        {**WINDOW, "filters": {"host": []}},
        {**WINDOW, "filters": {"level": "loud"}},
        {**WINDOW, "filters": {"text": ["a", "b"]}},
        {**WINDOW, "filters": {"text": "a\ud800"}},
    ],
)
def test_query_refuses(body: dict[str, object]) -> None:
    with pytest.raises(ContractError):
        parse_query(body)


def test_count_by_and_step() -> None:
    count = parse_count({**WINDOW, "by": "service", "step": 3600})
    assert (count.by, count.step) == ("service", 3600)
    assert parse_count({**WINDOW, "by": "type"}).step is None


@pytest.mark.parametrize(
    "body",
    [
        {**WINDOW},
        {**WINDOW, "by": "text"},
        {**WINDOW, "by": "type", "step": 30},
        {**WINDOW, "by": "type", "step": 60},  # 1440 buckets
        {**WINDOW, "by": "type", "limit": 3},
    ],
)
def test_count_refuses(body: dict[str, object]) -> None:
    with pytest.raises(ContractError):
        parse_count(body)


LINE = {
    "time": "2026-12-22T10:00:00Z",
    "host": "h",
    "service": "s",
    "type": "sign-in.failed",
    "level": "warning",
    "text": "x",
    "fields": {"user.name": "root", "count": 3},
}


def test_line() -> None:
    entry = parse_line(LINE, now=NOW, retention_days=30)
    assert entry.fields == {"user.name": "root", "count": "3"}
    assert entry.observed == NOW


@pytest.mark.parametrize(
    "change",
    [
        {"time": "2025-01-01T00:00:00Z"},
        {"time": "2027-01-01T00:00:00Z"},
        {"time": "2026-12-22"},
        {"host": ""},
        {"service": None},
        {"level": "warn"},
        {"text": 1},
        {"type": "a b"},
        {"fields": {"_msg": "x"}},
        {"fields": {"host.name": "x"}},
        {"fields": {"a": {"b": 1}}},
        {"extra": 1},
    ],
)
def test_line_refuses(change: dict[str, object]) -> None:
    with pytest.raises(ContractError):
        parse_line({**LINE, **change}, now=NOW, retention_days=30)


def test_line_text_is_cut() -> None:
    entry = parse_line({**LINE, "text": "a" * 5000}, now=NOW, retention_days=30)
    assert len(entry.text) == 4000
