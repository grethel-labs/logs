"""The command of the image: serve, show the connection data, check the health."""

from __future__ import annotations

import argparse
import logging
import socket
import sys
import urllib.request

from logs_service import __version__, config, run, tls


def _health() -> int:
    """The store answers and the front listens."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:9428/health", timeout=3):
            pass
        socket.create_connection(("127.0.0.1", 8427), timeout=3).close()
    except OSError:
        return 1
    return 0


def _connection(settings: config.Config) -> None:
    """Address and authority a client needs. Tokens are never printed."""
    for name in settings.tls_names or ("<the address of this host>",):
        host = f"[{name}]" if ":" in name else name
        print(f"address: https://{host}:{settings.port}")
    if settings.tls_cert_file:
        print("certificate: your own (LOGS_TLS_CERT_FILE)")
        return
    files = tls.ensure(settings.data_dir, settings.tls_names)
    print(files.ca.read_text(encoding="ascii"), end="")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="logs-service", description=__doc__)
    parser.add_argument("--version", action="version", version=f"logs {__version__}")
    parser.add_argument(
        "command", nargs="?", default="serve", choices=("serve", "connection", "health")
    )
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(name)s: %(message)s", level=logging.WARNING, stream=sys.stderr)
    if args.command == "health":
        return _health()
    try:
        settings = config.load()
        if args.command == "connection":
            _connection(settings)
            return 0
        return run.serve(settings)
    except (config.ConfigError, tls.TlsError) as error:
        print(f"logs-service: {error}", file=sys.stderr)
        return 2
