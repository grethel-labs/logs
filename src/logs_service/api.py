"""The contract over HTTP, on the loopback address only: the front has checked the
token and TLS before a request arrives here."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol

from logs_service.contract import (
    ContractError,
    Count,
    Entry,
    Query,
    parse_count,
    parse_line,
    parse_query,
)

MAX_BODY = 8 * 1024 * 1024
MAX_LINES = 10_000
log = logging.getLogger("logs_service.api")


class Store(Protocol):
    """What a log store has to do to stand behind the contract."""

    def ingest(self, entries: list[Entry]) -> None: ...
    def query(self, query: Query) -> tuple[list[dict[str, Any]], int]: ...
    def count(self, count: Count) -> list[dict[str, Any]]: ...
    def status(self, now: datetime) -> dict[str, Any]: ...
    def healthy(self) -> bool: ...


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], store: Store, days: int, budget: int) -> None:
        super().__init__(address, Handler)
        self.store = store
        self.retention_days = days
        self.disk_budget_bytes = budget


class Handler(BaseHTTPRequestHandler):
    server: Server
    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """No access log: request lines of a log service would fill itself."""

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8", errors="replace")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes | None:
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            self._send(411, {"error": "send Content-Length"})
            return None
        length = self.headers.get("Content-Length", "0")
        if not length.isdigit() or int(length) > MAX_BODY:
            self.close_connection = True
            self._drain(int(length) if length.isdigit() else 0)
            self._send(413, {"error": f"at most {MAX_BODY} bytes"})
            return None
        return self.rfile.read(int(length))

    def _drain(self, length: int) -> None:
        """Read and drop a body that is too large, so the answer reaches the sender."""
        left = min(length, 8 * MAX_BODY)
        while left > 0 and (chunk := self.rfile.read(min(left, 65536))):
            left -= len(chunk)

    def do_GET(self) -> None:
        if self.path != "/v1/status":
            self._send(404, {"error": "unknown path"})
            return
        self._answer(self._status)

    def do_POST(self) -> None:
        action = {
            "/v1/query": self._query,
            "/v1/count": self._count,
            "/v1/lines": self._lines,
        }.get(self.path)
        if action is None:
            self._send(404, {"error": "unknown path"})
            return
        body = self._body()
        if body is not None:
            self._answer(lambda: action(body))

    def _answer(self, action: Any) -> None:
        try:
            self._send(200, action())
        except ContractError as error:
            self._send(400, {"error": str(error)})
        except (OSError, ValueError, KeyError) as error:
            log.warning("the store failed: %s", type(error).__name__)
            self._send(503, {"error": "the store does not answer"})

    def _status(self) -> dict[str, Any]:
        store = self.server.store
        healthy = store.healthy()
        body = {
            "healthy": healthy,
            "retention_days": self.server.retention_days,
            "disk_budget_bytes": self.server.disk_budget_bytes,
        }
        return body | (store.status(datetime.now(UTC)) if healthy else {})

    def _query(self, body: bytes) -> dict[str, Any]:
        entries, more = self.server.store.query(parse_query(_json(body, "the body")))
        return {"entries": entries, "more": more}

    def _count(self, body: bytes) -> dict[str, Any]:
        return {"counts": self.server.store.count(parse_count(_json(body, "the body")))}

    def _lines(self, body: bytes) -> dict[str, Any]:
        now = datetime.now(UTC)
        entries: list[Entry] = []
        for number, line in enumerate(body.split(b"\n"), 1):
            if not line.strip():
                continue
            if len(entries) == MAX_LINES:
                raise ContractError(f"at most {MAX_LINES} lines in one request")
            try:
                entries.append(parse_line(_json(line, "the line"), now, self.server.retention_days))
            except ContractError as error:
                raise ContractError(f"line {number}: {error}") from None
        if entries:
            self.server.store.ingest(entries)
        return {"accepted": len(entries)}


def _json(data: bytes, what: str) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise ContractError(f"{what} is not JSON") from None


def serve(store: Store, retention_days: int, disk_budget_bytes: int, port: int = 8081) -> Server:
    return Server(("127.0.0.1", port), store, retention_days, disk_budget_bytes)
