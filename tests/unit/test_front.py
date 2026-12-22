import json
import stat
from pathlib import Path

from logs_service import front
from logs_service.config import load
from logs_service.victorialogs import VictoriaLogs


def test_each_token_reaches_only_its_own_paths(tmp_path: Path) -> None:
    config = load(
        {
            "LOGS_WRITE_TOKEN": "w" * 32,
            "LOGS_READ_TOKEN": "r" * 32,
            "LOGS_DATA_DIR": str(tmp_path),
            "LOGS_RUNTIME_DIR": str(tmp_path / "run"),
        }
    )
    path = front.write_auth(config, VictoriaLogs.otlp_route(), api="http://127.0.0.1:8081")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    users = {u["bearer_token"]: u for u in json.loads(path.read_text())["users"]}
    paths = {t: sorted(p for m in u["url_map"] for p in m["src_paths"]) for t, u in users.items()}
    assert paths == {
        "w" * 32: ["/v1/lines", "/v1/logs"],
        "r" * 32: ["/v1/count", "/v1/query", "/v1/status"],
    }
    command = front.command(config, path, Path("c.crt"), Path("c.key"))
    # The front's own pages (metrics, reload, profiles) stay inside the container.
    assert "-httpInternalListenAddr=127.0.0.1:8427" in command
    assert "-tls" in command
