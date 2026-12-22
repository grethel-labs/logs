"""The front: the vendor's vmauth. It is the only listener of the container (besides the
optional syslog relay), speaks TLS and lets each token reach only its own paths."""

from __future__ import annotations

import json
import os
from pathlib import Path

from logs_service.config import Config

BINARY = "/usr/local/bin/vmauth"
WRITE_PATHS = ["/v1/logs", "/v1/lines"]
READ_PATHS = ["/v1/query", "/v1/count", "/v1/status"]


def write_auth(config: Config, otlp: tuple[str, list[str]], api: str) -> Path:
    """The token table, readable by the service's user only."""
    url, headers = otlp
    users = [
        {
            "bearer_token": config.write_token,
            "url_map": [
                {"src_paths": ["/v1/logs"], "url_prefix": url, "headers": headers},
                {"src_paths": ["/v1/lines"], "url_prefix": api},
            ],
        },
        {
            "bearer_token": config.read_token,
            "url_map": [{"src_paths": READ_PATHS, "url_prefix": api}],
        },
    ]
    config.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = config.runtime_dir / "auth.json"
    path.unlink(missing_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump({"users": users}, stream)
    return path


def command(config: Config, auth: Path, cert: Path, key: Path) -> list[str]:
    return [
        BINARY,
        f"-auth.config={auth}",
        f"-httpListenAddr=:{config.port}",
        "-httpInternalListenAddr=127.0.0.1:8427",
        "-tls",
        f"-tlsCertFile={cert}",
        f"-tlsKeyFile={key}",
        "-tlsMinVersion=TLS13",
        "-loggerFormat=json",
    ]
