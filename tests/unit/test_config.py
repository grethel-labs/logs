from pathlib import Path

import pytest

from logs_service.config import ConfigError, load

WRITE = "w" * 32
READ = "r" * 32


def env(**more: str) -> dict[str, str]:
    return {"LOGS_WRITE_TOKEN": WRITE, "LOGS_READ_TOKEN": READ, **more}


def test_defaults(tmp_path: Path) -> None:
    config = load(env(LOGS_DATA_DIR=str(tmp_path)))
    assert config.retention_days == 30
    assert config.memory_bytes == 1024**3
    assert config.syslog_sources == ()
    assert 0 < config.disk_budget_bytes <= 20 * 10**9


@pytest.mark.parametrize(
    ("write", "read"),
    [("", READ), (WRITE, ""), ("short", READ), (WRITE, WRITE), (WRITE, "has space " * 4)],
)
def test_bad_tokens_refused(write: str, read: str) -> None:
    with pytest.raises(ConfigError):
        load({"LOGS_WRITE_TOKEN": write, "LOGS_READ_TOKEN": read})


def test_token_from_file(tmp_path: Path) -> None:
    (tmp_path / "w").write_text(WRITE + "\n")
    config = load({"LOGS_WRITE_TOKEN_FILE": str(tmp_path / "w"), "LOGS_READ_TOKEN": READ})
    assert config.write_token == WRITE


@pytest.mark.parametrize(
    "bad",
    [
        {"LOGS_RETENTION_DAYS": "0"},
        {"LOGS_RETENTION_DAYS": "ten"},
        {"LOGS_DISK_BUDGET_BYTES": "-1"},
        {"LOGS_MEMORY_BYTES": "1000"},
        {"LOGS_SYSLOG_SOURCES": "router.example"},
        {"LOGS_SYSLOG_SOURCES": "192.0.2.0/24"},
        {"LOGS_TLS_CERT_FILE": "/x"},
    ],
)
def test_bad_values_refused(bad: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        load(env(**bad))


def test_syslog_sources_are_normalised() -> None:
    config = load(env(LOGS_SYSLOG_SOURCES="192.0.2.1, 2001:DB8::1,192.0.2.1"))
    assert config.syslog_sources == ("192.0.2.1", "2001:db8::1")
