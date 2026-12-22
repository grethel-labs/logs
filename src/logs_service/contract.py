"""The contract between a client and a log service (docs/contract.md). Independent of
the store: everything that comes from outside is checked here and handed on as values."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

LEVELS = ("debug", "info", "notice", "warning", "error", "critical")
FILTERS = ("host", "service", "type", "level", "text")
COUNT_BY = ("type", "service", "host")
DEFAULT_TYPE = "service.log"
MAX_TEXT = 4000
MAX_VALUE = 200
MAX_VALUES = 50
MAX_LIMIT = 1000
MAX_BUCKETS = 1000
MAX_FIELDS = 50
_FIELD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,99}\Z")
_TYPE = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
# Names an entry uses itself, in the contract or in a store.
RESERVED = frozenset(
    {"time", "observed", "host", "service", "type", "level", "text", "fields",
     "host.name", "service.name", "opstend.type", "severity", "severity_number",
     "severity_text", "hostname", "app_name", "observed_time"}
)  # fmt: skip


class ContractError(ValueError):
    """The request is not what the contract allows."""


@dataclass(frozen=True)
class Filters:
    host: tuple[str, ...] = ()
    service: tuple[str, ...] = ()
    type: tuple[str, ...] = ()
    level: tuple[str, ...] = ()
    text: str | None = None


@dataclass(frozen=True)
class Query:
    start: datetime
    end: datetime
    filters: Filters
    limit: int


@dataclass(frozen=True)
class Count:
    start: datetime
    end: datetime
    filters: Filters
    by: str
    step: int | None


@dataclass(frozen=True)
class Entry:
    time: datetime
    observed: datetime
    host: str
    service: str
    type: str
    level: str
    text: str
    fields: dict[str, str]


def _only(body: Any, allowed: tuple[str, ...], what: str) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ContractError(f"{what} must be a JSON object")
    unknown = sorted(set(body) - set(allowed))
    if unknown:
        raise ContractError(f"{what}: unknown key {unknown[0]!r}")
    return body


def _string(value: Any, what: str, limit: int = MAX_VALUE) -> str:
    if not isinstance(value, str) or not value or len(value) > limit:
        raise ContractError(f"{what} must be a text of 1 to {limit} characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ContractError(f"{what} is not valid Unicode") from None
    return value


def instant(value: Any, what: str) -> datetime:
    """An ISO 8601 time with a zone; never a bare local time."""
    if not isinstance(value, str) or "T" not in value:
        raise ContractError(f"{what} must be a time such as 2026-12-22T08:40:00+01:00")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ContractError(f"{what} must be a time such as 2026-12-22T08:40:00+01:00") from None
    if parsed.tzinfo is None:
        raise ContractError(f"{what} needs a time zone")
    return parsed.astimezone(UTC)


def _values(value: Any, what: str) -> tuple[str, ...]:
    values = value if isinstance(value, list) else [value]
    if not values or len(values) > MAX_VALUES:
        raise ContractError(f"{what} takes 1 to {MAX_VALUES} values")
    return tuple(_string(item, what) for item in values)


def _filters(raw: Any) -> Filters:
    given = _only({} if raw is None else raw, FILTERS, "filters")
    found: dict[str, Any] = {
        name: _values(given[name], name) for name in FILTERS[:-1] if name in given
    }
    if any(level not in LEVELS for level in found.get("level", ())):
        raise ContractError(f"level is one of {', '.join(LEVELS)}")
    if "text" in given:
        found["text"] = _string(given["text"], "text")
    return Filters(**found)


def _window(body: dict[str, Any]) -> tuple[datetime, datetime]:
    start, end = instant(body.get("from"), "from"), instant(body.get("to"), "to")
    if start >= end:
        raise ContractError("from must be before to")
    return start, end


def _integer(value: Any, what: str, low: int, high: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ContractError(f"{what} must be a whole number from {low} to {high}")
    return value


def parse_query(body: Any) -> Query:
    body = _only(body, ("from", "to", "filters", "limit"), "a query")
    start, end = _window(body)
    limit = _integer(body.get("limit", 100), "limit", 1, MAX_LIMIT)
    return Query(start, end, _filters(body.get("filters")), limit)


def parse_count(body: Any) -> Count:
    body = _only(body, ("from", "to", "filters", "by", "step"), "a count")
    start, end = _window(body)
    by = body.get("by")
    if by not in COUNT_BY:
        raise ContractError(f"by is one of {', '.join(COUNT_BY)}")
    step = body.get("step")
    if step is not None:
        step = _integer(step, "step", 60, 7 * 86400)
        if (end - start).total_seconds() / step > MAX_BUCKETS:
            raise ContractError(f"at most {MAX_BUCKETS} steps; use a longer step")
    return Count(start, end, _filters(body.get("filters")), by, step)


def _field(name: Any, value: Any) -> str:
    if not isinstance(name, str) or not _FIELD_NAME.match(name) or name in RESERVED:
        raise ContractError(f"fields: the name {name!r} is not allowed")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float) and math.isfinite(value):
        return str(value)
    if isinstance(value, str) and value == "":
        return ""
    return _string(value, f"fields.{name}", MAX_TEXT)


def parse_line(body: Any, now: datetime, retention_days: int) -> Entry:
    body = _only(body, ("time", "host", "service", "type", "level", "text", "fields"), "a line")
    time = instant(body.get("time"), "time")
    if time < now - timedelta(days=retention_days) or time > now + timedelta(days=1):
        raise ContractError("time lies outside the retention or in the future")
    kind = body.get("type", DEFAULT_TYPE)
    if not isinstance(kind, str) or not _TYPE.match(kind):
        raise ContractError("type is a short name such as sign-in.failed")
    level = body.get("level", "info")
    if level not in LEVELS:
        raise ContractError(f"level is one of {', '.join(LEVELS)}")
    text = body.get("text")
    if not isinstance(text, str):
        raise ContractError("text is missing")
    fields = body.get("fields", {})
    if not isinstance(fields, dict) or len(fields) > MAX_FIELDS:
        raise ContractError(f"fields is an object of at most {MAX_FIELDS} values")
    return Entry(
        time=time,
        observed=now,
        host=_string(body.get("host"), "host"),
        service=_string(body.get("service"), "service"),
        type=kind,
        level=level,
        text=_string(text[:MAX_TEXT], "text", MAX_TEXT),
        fields={name: _field(name, value) for name, value in fields.items()},
    )
