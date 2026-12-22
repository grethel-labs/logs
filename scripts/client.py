"""A small client of the contract for the check program and the image tests."""

import json
import ssl
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from typing import Any

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest


class Client:
    def __init__(self, base: str, ca: str | None, write: str, read: str) -> None:
        self.base = base.rstrip("/")
        self.context = ssl.create_default_context(cafile=ca) if base.startswith("https") else None
        self.write = write
        self.read = read

    def request(
        self,
        path: str,
        token: str | None,
        data: bytes | None = None,
        content: str = "application/json",
    ) -> tuple[int, bytes]:
        headers = {"Content-Type": content}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, context=self.context, timeout=60) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def ok(self, path: str, token: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        status, answer = self.request(path, token, data)
        if status != 200:
            raise AssertionError(f"{path}: status {status}: {answer[:200]!r}")
        return json.loads(answer)

    def lines(self, lines: list[dict[str, Any]]) -> tuple[int, bytes]:
        data = "\n".join(json.dumps(line) for line in lines).encode()
        return self.request("/v1/lines", self.write, data, "application/x-ndjson")

    def otlp(self, records: list[dict[str, Any]], token: str | None = None) -> tuple[int, bytes]:
        return self.request(
            "/v1/logs",
            self.write if token is None else token,
            otlp_request(records),
            "application/x-protobuf",
        )

    def query(self, filters: dict[str, Any], limit: int = 100, days: int = 1) -> Any:
        return self.ok("/v1/query", self.read, window(days) | {"filters": filters, "limit": limit})

    def wait(self, filters: dict[str, Any], count: int, seconds: float = 15) -> Any:
        """Ask until ``count`` entries are there: a store makes them visible after a moment."""
        deadline = time.monotonic() + seconds
        while True:
            found = self.query(filters)
            if len(found["entries"]) + found["more"] >= count or time.monotonic() > deadline:
                return found
            time.sleep(0.3)


def window(days: int = 1) -> dict[str, str]:
    now = datetime.now(UTC)
    return {
        "from": (now - timedelta(days=days)).isoformat(),
        "to": (now + timedelta(hours=1)).isoformat(),
    }


def otlp_request(records: list[dict[str, Any]]) -> bytes:
    """``records``: host, service, text, severity (number), type, attributes."""
    message = ExportLogsServiceRequest()
    for record in records:
        resource = message.resource_logs.add()
        for key, value in (("host.name", record["host"]), ("service.name", record["service"])):
            attribute = resource.resource.attributes.add()
            attribute.key = key
            attribute.value.string_value = value
        entry = resource.scope_logs.add().log_records.add()
        entry.time_unix_nano = record.get("time_ns", time.time_ns())
        entry.severity_number = record.get("severity", 9)
        entry.body.string_value = record["text"]
        attributes = dict(record.get("attributes", {}))
        if "type" in record:
            attributes["opstend.type"] = record["type"]
        for key, value in attributes.items():
            attribute = entry.attributes.add()
            attribute.key = key
            attribute.value.string_value = str(value)
    return message.SerializeToString()
