"""Check a running log service against the contract (docs/contract.md).

    LOGS_WRITE_TOKEN=... LOGS_READ_TOKEN=... \\
        uv run python scripts/check_contract.py https://HOST:8444 --ca ca.crt

It writes a few marked lines (host "contract-check") and reads them back. It works
against any service that implements the contract, not only the image of this repository.
"""

import argparse
import json
import os
import secrets
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from client import Client, window

HOSTILE = [
    'x" OR *',
    '" | stats count() as n | "',
    "* OR _time:1y",
    "x\\",
    "a\nb | delete",
    '"*',
    '{host.name=~".*"}',
    "options(ignore_global_time_filter=true) *",
]


def check_access(client: Client, mark: str) -> None:
    """Without a token nothing; each token only for its own direction."""
    record = {"host": "contract-check", "service": mark, "text": f"{mark} must not arrive"}
    body = json.dumps(window()).encode()
    for token in (None, "not-a-token-of-this-service"):
        assert client.request("/v1/query", token, body)[0] in (400, 401, 403), "read without token"
        assert client.request("/v1/logs", token, b"")[0] in (400, 401, 403), "write without token"
    assert client.otlp([record], token=client.read)[0] >= 400, "the read token could write"
    assert client.request("/v1/query", client.write, body)[0] >= 400, "the write token could read"
    assert client.request("/v1/status", client.write)[0] >= 400, "the write token read the status"
    for path in ("/metrics", "/-/reload", "/select/logsql/query?query=*", "/debug/pprof/"):
        for token in (client.read, client.write):
            assert client.request(path, token)[0] >= 400, f"{path} is served"
    # A path that climbs from the own direction into the other one stays refused.
    for path in ("/v1/lines/../query", "/v1/lines/%2e%2e/query", "/v1/logs/../status"):
        assert client.request(path, client.write, body)[0] >= 400, f"{path} is served"


def check_otlp(client: Client, mark: str) -> None:
    status, answer = client.otlp(
        [
            {
                "host": "contract-check",
                "service": mark,
                "text": f"{mark} Failed password for root",
                "severity": 13,
                "type": "sign-in.failed",
                "attributes": {"user.name": "root", "client.address": "192.0.2.10"},
            }
        ]
    )
    assert status == 200, f"OTLP refused: {status} {answer[:200]!r}"
    found = client.wait({"service": mark, "type": "sign-in.failed"}, 1)
    assert len(found["entries"]) == 1, found
    entry = found["entries"][0]
    assert (entry["host"], entry["level"]) == ("contract-check", "warning"), entry
    assert entry["fields"]["client.address"] == "192.0.2.10", entry
    assert entry["text"].endswith("Failed password for root"), entry


def check_lines(client: Client, mark: str) -> None:
    now = datetime.now(UTC).isoformat()
    base = {"time": now, "host": "contract-check", "service": f"{mark}-lines"}
    levels = ["debug", "info", "notice", "warning", "error", "critical"]
    status, answer = client.lines([base | {"level": lv, "text": f"level {lv}"} for lv in levels])
    assert status == 200, f"lines refused: {status} {answer[:200]!r}"
    service = f"{mark}-lines"
    found = client.wait({"service": service}, 6)
    assert len(found["entries"]) == 6, found
    for level in levels:
        only = client.query({"service": service, "level": level})["entries"]
        assert [e["text"] for e in only] == [f"level {level}"], (level, only)
    two = client.query({"service": service}, limit=2)
    assert (len(two["entries"]), two["more"]) == (2, 4), two
    times = [e["time"] for e in found["entries"]]
    assert times == sorted(times, reverse=True), "not newest first"
    untyped = client.query({"service": service, "type": "service.log"})
    assert len(untyped["entries"]) == 6, untyped


def check_count(client: Client, mark: str) -> None:
    body: dict[str, Any] = window() | {"filters": {"host": "contract-check"}, "by": "service"}
    counts = {c["key"]: c["count"] for c in client.ok("/v1/count", client.read, body)["counts"]}
    assert (counts[mark], counts[f"{mark}-lines"]) == (1, 6), counts
    body = window() | {"filters": {"service": mark}, "by": "type", "step": 3600}
    counts = client.ok("/v1/count", client.read, body)["counts"]
    assert [(c["key"], c["count"]) for c in counts] == [("sign-in.failed", 1)], counts
    assert counts[0]["start"], counts


def check_injection(client: Client, mark: str) -> None:
    """Text and filter values are values: they never change the query."""
    service = f"{mark}-injection"
    now = datetime.now(UTC).isoformat()
    base = {"time": now, "host": "contract-check", "service": service}
    status, _ = client.lines(
        [base | {"text": f"marker {i} {hostile} end"} for i, hostile in enumerate(HOSTILE)]
        + [base | {"text": "an ordinary line"}]
    )
    assert status == 200
    client.wait({"service": service}, len(HOSTILE) + 1)
    for hostile in HOSTILE:
        found = client.query({"service": service, "text": hostile})
        texts = [e["text"] for e in found["entries"]]
        assert any(hostile in t for t in texts), f"{hostile!r} does not find its own line"
        assert "an ordinary line" not in texts, f"{hostile!r} matched everything"
        for name in ("service", "host", "type"):
            found = client.query({"service": service, name: hostile})
            assert found["entries"] == [], f"{name}={hostile!r} matched"
    status, _ = client.request(
        "/v1/query", client.read, json.dumps(window() | {"query": "*"}).encode()
    )
    assert status == 400, "a raw query was taken"


def check_status(client: Client, mark: str) -> None:
    status = client.ok("/v1/status", client.read)
    assert status["healthy"] is True, status
    for name in ("disk_used_bytes", "disk_free_bytes", "disk_budget_bytes", "retention_days"):
        assert status[name] > 0, (name, status)
    assert status["oldest"], status
    assert status["entries_per_minute"] > 0, status


CHECKS: list[Callable[[Client, str], None]] = [
    check_access,
    check_otlp,
    check_lines,
    check_count,
    check_injection,
    check_status,
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--ca", help="certificate authority of the service (PEM)")
    args = parser.parse_args()
    client = Client(
        args.url, args.ca, os.environ["LOGS_WRITE_TOKEN"], os.environ["LOGS_READ_TOKEN"]
    )
    mark = f"check-{secrets.token_hex(4)}"
    failed = 0
    for check in CHECKS:
        name = check.__name__.removeprefix("check_")
        try:
            check(client, mark)
        except (AssertionError, KeyError, OSError) as error:
            failed += 1
            print(f"FAILED {name}: {error}")
        else:
            print(f"ok     {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
