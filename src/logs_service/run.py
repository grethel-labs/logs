"""One container, two programs of the vendor and a few lines around them: the store on
the loopback address, the front with TLS and tokens, the contract API between them and
the optional syslog relay. When one of the two programs ends, the service ends, and the
container runtime starts it again."""

from __future__ import annotations

import logging
import signal
import subprocess
import threading
import time

from logs_service import api, front, tls
from logs_service.config import Config
from logs_service.syslog import Relay
from logs_service.victorialogs import VictoriaLogs

API_PORT = 8081
STOP_SECONDS = 30
log = logging.getLogger("logs_service")


def _child_env(memory: int) -> dict[str, str]:
    """The programs get no environment of ours: the tokens stay out of it."""
    return {"GOMEMLIMIT": str(memory), "TMPDIR": "/tmp"}  # noqa: S108


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def serve(config: Config) -> int:
    stopping = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopping.set())

    if config.tls_cert_file and config.tls_key_file:
        cert, key = config.tls_cert_file, config.tls_key_file
    else:
        files = tls.ensure(config.data_dir, config.tls_names)
        cert, key = files.cert, files.key
    (config.data_dir / "store").mkdir(parents=True, exist_ok=True)
    store = VictoriaLogs(config)
    contract = f"http://127.0.0.1:{API_PORT}"
    auth = front.write_auth(config, store.otlp_route(), contract)

    server = api.serve(store, config.retention_days, config.disk_budget_bytes, API_PORT)
    relay = None
    if config.syslog_sources:
        backends = {
            source: store.syslog_backend(index)
            for index, source in enumerate(config.syslog_sources)
        }
        relay = Relay(backends, config.syslog_port)

    processes = [
        subprocess.Popen(store.command(), env=_child_env(config.memory_bytes * 3 // 4))  # noqa: S603
    ]
    try:
        while not (stopping.is_set() or store.healthy() or processes[0].poll() is not None):
            stopping.wait(0.2)
        if processes[0].poll() is None and not stopping.is_set():
            threading.Thread(target=server.serve_forever, daemon=True).start()
            if relay:
                relay.start()
            processes.append(
                subprocess.Popen(  # noqa: S603
                    front.command(config, auth, cert, key),
                    env=_child_env(config.memory_bytes // 8),
                )
            )
            log.warning(
                "serving on port %d, keeping %d days and at most %d bytes",
                config.port, config.retention_days, config.disk_budget_bytes,
            )  # fmt: skip
        renewed = time.monotonic()
        while not stopping.wait(1):
            if any(process.poll() is not None for process in processes):
                break
            if not config.tls_cert_file and time.monotonic() - renewed > 86400:
                # The front reads the certificate files again by itself.
                tls.ensure(config.data_dir, config.tls_names)
                renewed = time.monotonic()
    finally:
        # The front first, so nothing arrives any more; then the store writes what it holds.
        for process in reversed(processes):
            _stop(process)
        if relay:
            relay.stop()
        server.server_close()
        auth.unlink(missing_ok=True)
    return 0 if stopping.is_set() else 1
