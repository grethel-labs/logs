"""Settings from the environment. Anything that is wrong stops the start with a sentence."""

from __future__ import annotations

import ipaddress
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MIN_TOKEN = 24
DEFAULT_RETENTION_DAYS = 30
DEFAULT_MEMORY = 1024**3
MIN_MEMORY = 256 * 1024**2
MAX_DEFAULT_BUDGET = 20 * 10**9
MAX_SOURCES = 64


class ConfigError(ValueError):
    """A setting cannot be used."""


@dataclass(frozen=True)
class Config:
    data_dir: Path
    runtime_dir: Path
    write_token: str
    read_token: str
    retention_days: int
    disk_budget_bytes: int
    memory_bytes: int
    port: int
    syslog_sources: tuple[str, ...]
    syslog_port: int
    syslog_timezone: str
    tls_names: tuple[str, ...]
    tls_cert_file: Path | None
    tls_key_file: Path | None


def _number(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} is not a whole number") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


def _token(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if not value and env.get(f"{name}_FILE"):
        try:
            value = Path(env[f"{name}_FILE"]).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"{name}_FILE cannot be read: {exc.strerror}") from None
    if len(value) < MIN_TOKEN or not value.isascii() or not value.isprintable() or " " in value:
        raise ConfigError(f"{name} needs at least {MIN_TOKEN} printable characters without spaces")
    return value


def _list(env: Mapping[str, str], name: str) -> list[str]:
    return [part.strip() for part in env.get(name, "").split(",") if part.strip()]


def _sources(env: Mapping[str, str]) -> tuple[str, ...]:
    found: list[str] = []
    for part in _list(env, "LOGS_SYSLOG_SOURCES"):
        try:
            address = str(ipaddress.ip_address(part))
        except ValueError:
            raise ConfigError(f"LOGS_SYSLOG_SOURCES: {part!r} is not one IP address") from None
        if address not in found:
            found.append(address)
    if len(found) > MAX_SOURCES:
        raise ConfigError(f"LOGS_SYSLOG_SOURCES allows at most {MAX_SOURCES} addresses")
    return tuple(found)


def _default_budget(data_dir: Path) -> int:
    """20 GB or 5 % of the storage of the data directory, whichever is smaller."""
    folder = data_dir
    while not folder.exists():
        folder = folder.parent
    return min(MAX_DEFAULT_BUDGET, shutil.disk_usage(folder).total // 20)


def load(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    data_dir = Path(env.get("LOGS_DATA_DIR") or "/data")
    write, read = _token(env, "LOGS_WRITE_TOKEN"), _token(env, "LOGS_READ_TOKEN")
    if write == read:
        raise ConfigError("the write token and the read token must differ")
    cert, key = env.get("LOGS_TLS_CERT_FILE"), env.get("LOGS_TLS_KEY_FILE")
    if bool(cert) != bool(key):
        raise ConfigError("set both LOGS_TLS_CERT_FILE and LOGS_TLS_KEY_FILE, or neither")
    return Config(
        data_dir=data_dir,
        runtime_dir=Path(env.get("LOGS_RUNTIME_DIR") or "/tmp/logs-service"),  # noqa: S108
        write_token=write,
        read_token=read,
        retention_days=_number(env, "LOGS_RETENTION_DAYS", DEFAULT_RETENTION_DAYS, 1, 3650),
        disk_budget_bytes=_number(
            env, "LOGS_DISK_BUDGET_BYTES", _default_budget(data_dir), 10**6, 10**15
        ),
        memory_bytes=_number(env, "LOGS_MEMORY_BYTES", DEFAULT_MEMORY, MIN_MEMORY, 2**50),
        port=_number(env, "LOGS_PORT", 8444, 1024, 65535),
        syslog_sources=_sources(env),
        syslog_port=_number(env, "LOGS_SYSLOG_PORT", 5514, 1024, 65535),
        syslog_timezone=env.get("LOGS_SYSLOG_TIMEZONE") or "UTC",
        tls_names=tuple(_list(env, "LOGS_TLS_NAMES")),
        tls_cert_file=Path(cert) if cert else None,
        tls_key_file=Path(key) if key else None,
    )
