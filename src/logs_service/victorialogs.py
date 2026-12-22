"""VictoriaLogs behind the contract. This module is all that knows the store: the query
language, the field names, the process and its flags. Another store is another module
with the same class surface (see ``logs_service.api.Store``).

Every value from outside becomes one double-quoted LogsQL string; field names, pipes
and operators are written here only.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from logs_service.config import Config
from logs_service.contract import (
    DEFAULT_TYPE,
    MAX_TEXT,
    Count,
    Entry,
    Filters,
    Query,
)

# OpenTelemetry severity numbers per level (syslog severities as OpenTelemetry maps them).
SEVERITY_NUMBERS = {
    "debug": range(1, 9),
    "info": range(9, 10),
    "notice": range(10, 13),
    "warning": range(13, 17),
    "error": range(17, 18),
    "critical": range(18, 25),
}
SYSLOG_SEVERITIES = {
    "debug": (7,),
    "info": (6,),
    "notice": (5,),
    "warning": (4,),
    "error": (3,),
    "critical": (0, 1, 2),
}
# The number written for a line that arrives with a level.
NUMBER_OF = {"debug": 5, "info": 9, "notice": 10, "warning": 13, "error": 17, "critical": 18}
_HIDDEN = frozenset(
    {"_msg", "_time", "_stream", "_stream_id", "host.name", "service.name", "opstend.type",
     "severity_number", "severity_text", "severity", "level", "hostname", "app_name",
     "format", "priority", "facility"}
)  # fmt: skip
_GROUP = {
    "host": ("host.name", "hostname"),
    "service": ("service.name", "app_name"),
    "type": ("opstend.type",),
}


def quoted(value: str) -> str:
    """One LogsQL string literal. Its escapes are those of JSON strings."""
    return json.dumps(value, ensure_ascii=False)


def _stamp(time: datetime) -> str:
    return time.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _any_of(*terms: str) -> str:
    return "(" + " OR ".join(terms) + ")"


def _equals(field: str, value: str) -> str:
    return f"{quoted(field)}:={quoted(value)}"


def expression(start: datetime, end: datetime, filters: Filters) -> str:
    parts = [f"_time:[{_stamp(start)}, {_stamp(end)})"]
    for name, values in (("host", filters.host), ("service", filters.service)):
        if values:
            parts.append(_any_of(*(_equals(f, v) for v in values for f in _GROUP[name])))
    if filters.type:
        terms = [_equals("opstend.type", value) for value in filters.type]
        if DEFAULT_TYPE in filters.type:
            terms.append(_equals("opstend.type", ""))
        parts.append(_any_of(*terms))
    if filters.level:
        terms = [
            _equals("severity_number", str(number))
            for level in filters.level
            for number in SEVERITY_NUMBERS[level]
        ]
        terms += [
            _equals("severity", str(number))
            for level in filters.level
            for number in SYSLOG_SEVERITIES[level]
        ]
        parts.append(_any_of(*terms))
    if filters.text is not None:
        parts.append(f"_msg:{quoted(filters.text)}")
    return " ".join(parts)


def _level(row: dict[str, str]) -> str | None:
    for field, table in (("severity_number", SEVERITY_NUMBERS), ("severity", SYSLOG_SEVERITIES)):
        if row.get(field, "").isdigit():
            number = int(row[field])
            for level, numbers in table.items():
                if number in numbers:
                    return level
    return None


def entry_from_row(row: dict[str, str]) -> dict[str, Any]:
    return {
        "time": row.get("_time", ""),
        "host": row.get("host.name") or row.get("hostname") or "unknown",
        "service": row.get("service.name") or row.get("app_name") or "unknown",
        "type": row.get("opstend.type") or DEFAULT_TYPE,
        "level": _level(row),
        "text": row.get("_msg", "")[:MAX_TEXT],
        "fields": {
            name: value[:MAX_TEXT] for name, value in sorted(row.items()) if name not in _HIDDEN
        },
    }


class VictoriaLogs:
    binary = "/usr/local/bin/victoria-logs"

    def __init__(self, config: Config, base: str = "http://127.0.0.1:9428") -> None:
        self.config = config
        self.base = base

    def command(self) -> list[str]:
        """The store process: listening inside the container only."""
        config = self.config
        command = [
            self.binary,
            "-httpListenAddr=127.0.0.1:9428",
            f"-storageDataPath={config.data_dir / 'store'}",
            f"-retentionPeriod={config.retention_days}d",
            f"-retention.maxDiskSpaceUsageBytes={config.disk_budget_bytes}",
            f"-memory.allowedBytes={config.memory_bytes // 2}",
            f"-syslog.timezone={config.syslog_timezone}",
            "-loggerFormat=json",
        ]
        for index, source in enumerate(config.syslog_sources):
            port = self.syslog_backend(index)
            extra = json.dumps({"source.address": source})
            command += [
                f"-syslog.listenAddr.tcp=127.0.0.1:{port}",
                f"-syslog.listenAddr.udp=127.0.0.1:{port}",
                f"-syslog.extraFields.tcp={extra}",
                f"-syslog.extraFields.udp={extra}",
            ]
        return command

    @staticmethod
    def syslog_backend(index: int) -> int:
        return 15000 + index

    @staticmethod
    def otlp_route() -> tuple[str, list[str]]:
        """Where the front sends OTLP/HTTP ``/v1/logs``, and the headers it sets."""
        return (
            "http://127.0.0.1:9428/insert/opentelemetry",
            [
                "VL-Stream-Fields: host.name,service.name",
                "AccountID: 0",
                "ProjectID: 0",
            ],
        )

    def _call(self, path: str, body: bytes | None = None) -> str:
        request = urllib.request.Request(self.base + path, data=body)  # noqa: S310
        with urllib.request.urlopen(request, timeout=35) as answer:  # noqa: S310
            return str(answer.read().decode("utf-8", errors="replace"))

    def _rows(self, query: str) -> list[dict[str, str]]:
        form = urllib.parse.urlencode({"query": query}).encode()
        text = self._call("/select/logsql/query", form)
        return [json.loads(line) for line in text.splitlines() if line]

    def healthy(self) -> bool:
        try:
            return self._call("/health").startswith("OK")
        except OSError:
            return False

    def ingest(self, entries: list[Entry]) -> None:
        lines = []
        for entry in entries:
            row = {
                **entry.fields,
                "_time": _stamp(entry.time),
                "_msg": entry.text,
                "host.name": entry.host,
                "service.name": entry.service,
                "opstend.type": entry.type,
                "severity_number": str(NUMBER_OF[entry.level]),
                "observed_time": _stamp(entry.observed),
            }
            lines.append(json.dumps(row, ensure_ascii=False))
        self._call(
            "/insert/jsonline?_stream_fields=host.name,service.name",
            body="\n".join(lines).encode(),
        )

    def query(self, query: Query) -> tuple[list[dict[str, Any]], int]:
        found = expression(query.start, query.end, query.filters)
        rows = self._rows(f"{found} | sort by (_time) desc | limit {query.limit}")
        total = len(rows)
        if total == query.limit:
            total = int(self._rows(f"{found} | stats count() as n")[0]["n"])
        return [entry_from_row(row) for row in rows], max(0, total - len(rows))

    def count(self, count: Count) -> list[dict[str, Any]]:
        fields = [quoted(name) for name in _GROUP[count.by]]
        if count.step:
            fields.insert(0, f"_time:{count.step}s")
        found = expression(count.start, count.end, count.filters)
        rows = self._rows(f"{found} | stats by ({', '.join(fields)}) count() as n")
        totals: Counter[tuple[str, str]] = Counter()
        fallback = DEFAULT_TYPE if count.by == "type" else "unknown"
        for row in rows:
            key = next((row[name] for name in _GROUP[count.by] if row.get(name)), fallback)
            totals[(row.get("_time", ""), key)] += int(row["n"])
        return [
            {"key": key, "count": n} | ({"start": start} if count.step else {})
            for (start, key), n in sorted(totals.items(), key=lambda item: (item[0][0], -item[1]))
        ]

    def status(self, now: datetime) -> dict[str, Any]:
        metrics = self._call("/metrics")
        used = sum(
            float(value) for value in re.findall(r"^vl_data_size_bytes\{.*\} (\S+)$", metrics, re.M)
        )
        free = re.search(r"^vl_free_disk_space_bytes\{.*\} (\S+)$", metrics, re.M)
        oldest = self._rows("* | stats min(_time) as oldest")
        recent = expression(now - timedelta(minutes=5), now + timedelta(minutes=1), Filters())
        lately = int(self._rows(f"{recent} | stats count() as n")[0]["n"])
        return {
            "disk_used_bytes": int(used),
            "disk_free_bytes": int(float(free.group(1))) if free else None,
            "oldest": (oldest[0].get("oldest") or None) if oldest else None,
            "entries_per_minute": round(lately / 5, 1),
        }
