import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest

from logs_service import api
from logs_service.contract import Count, Entry, Query


class FakeStore:
    def __init__(self) -> None:
        self.lines: list[Entry] = []
        self.broken = False

    def ingest(self, entries: list[Entry]) -> None:
        self.lines += entries

    def query(self, query: Query) -> tuple[list[dict[str, Any]], int]:
        if self.broken:
            raise OSError("store is down")
        return [{"text": query.filters.text}], 2

    def count(self, count: Count) -> list[dict[str, Any]]:
        return [{"key": count.by, "count": 1}]

    def status(self, now: datetime) -> dict[str, Any]:
        return {"oldest": None}

    def healthy(self) -> bool:
        return True


@pytest.fixture
def service() -> Iterator[tuple[str, FakeStore]]:
    store = FakeStore()
    server = api.serve(store, retention_days=30, disk_budget_bytes=5, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", store
    server.shutdown()
    server.server_close()


def call(url: str, body: bytes | None = None) -> tuple[int, Any]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=5) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read())


def test_query_count_status(service: tuple[str, FakeStore]) -> None:
    base, _ = service
    window = {"from": "2026-12-22T00:00:00Z", "to": "2026-12-23T00:00:00Z"}
    body = json.dumps({**window, "filters": {"text": "a"}}).encode()
    assert call(f"{base}/v1/query", body) == (200, {"entries": [{"text": "a"}], "more": 2})
    body = json.dumps({**window, "by": "type"}).encode()
    assert call(f"{base}/v1/count", body) == (200, {"counts": [{"key": "type", "count": 1}]})
    status, answer = call(f"{base}/v1/status")
    assert status == 200
    assert answer["healthy"] is True
    assert (answer["retention_days"], answer["disk_budget_bytes"]) == (30, 5)


def test_lines_are_all_or_nothing(service: tuple[str, FakeStore]) -> None:
    base, store = service
    good = json.dumps(
        {"time": datetime.now().astimezone().isoformat(), "host": "h", "service": "s", "text": "t"}
    )
    status, answer = call(f"{base}/v1/lines", f"{good}\nnot json\n".encode())
    assert status == 400
    assert "line 2" in answer["error"]
    assert store.lines == []
    assert call(f"{base}/v1/lines", f"{good}\n\n{good}\n".encode()) == (200, {"accepted": 2})
    assert len(store.lines) == 2


def test_errors(service: tuple[str, FakeStore]) -> None:
    base, store = service
    assert call(f"{base}/v1/query", b"{")[0] == 400
    assert call(f"{base}/v1/query", b"{}")[0] == 400
    assert call(f"{base}/nothing")[0] == 404
    assert call(f"{base}/v1/query", b"x" * (api.MAX_BODY + 1))[0] == 413
    store.broken = True
    window = {"from": "2026-12-22T00:00:00Z", "to": "2026-12-23T00:00:00Z"}
    status, answer = call(f"{base}/v1/query", json.dumps(window).encode())
    assert status == 503
    assert answer == {"error": "the store does not answer"}
