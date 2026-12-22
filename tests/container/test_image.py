import secrets
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import ENGINE, IMAGE, Service, engine, remove, start

import check_contract
from client import window


@pytest.mark.parametrize("check", check_contract.CHECKS, ids=lambda c: c.__name__)
def test_contract(service: Service, check: object) -> None:
    # The checks build on each other in this order, under one mark.
    assert callable(check)
    check(service.client, "image")


def test_the_store_listens_inside_only(service: Service) -> None:
    said = service.inside(
        "import socket\n"
        "own = socket.gethostbyname(socket.gethostname())\n"
        "for port in (9428, 8081, 8427, 15000):\n"
        "    s = socket.socket(); s.settimeout(2)\n"
        "    print(port, s.connect_ex((own, port)) != 0, own.startswith('127.'))\n"
    )
    assert [line.split() for line in said.splitlines()] == [
        [str(port), "True", "False"] for port in (9428, 8081, 8427, 15000)
    ]


def test_no_plain_http(service: Service) -> None:
    import http.client

    port = int(service.client.base.rsplit(":", 1)[1])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/v1/status")
        assert connection.getresponse().status == 400
    finally:
        connection.close()


def test_health_and_tokens_out_of_the_children(service: Service) -> None:
    engine("exec", service.name, "logs-service", "health")
    seen = service.inside(
        "import os\n"
        "for pid in os.listdir('/proc'):\n"
        "    if not pid.isdigit() or int(pid) in (1, os.getpid()): continue\n"
        "    cmd = open(f'/proc/{pid}/cmdline','rb').read()\n"
        "    if b'vm' in cmd or b'victoria' in cmd:\n"
        "        print(cmd.split(b'\\0')[0].decode(),\n"
        "              b'TOKEN' in open(f'/proc/{pid}/environ','rb').read())\n"
    )
    assert sorted(seen.splitlines()) == [
        "/usr/local/bin/victoria-logs False",
        "/usr/local/bin/vmauth False",
    ]


def test_syslog_only_from_entered_addresses(service: Service) -> None:
    # Sent from inside: 127.0.0.1 is entered, the container's own address is not.
    service.inside(
        "import socket, time\n"
        "own = socket.gethostbyname(socket.gethostname())\n"
        "for host, word in (('127.0.0.1', 'entered'), (own, 'stranger')):\n"
        "    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
        "    u.sendto(f'<34>1 - udp-{word} app - - - {word} udp'.encode(), (host, 5514))\n"
        "    t = socket.create_connection((host, 5514), timeout=3)\n"
        "    try:\n"
        "        t.sendall(f'<34>1 - tcp-{word} app - - - {word} tcp\\n'.encode())\n"
        "        time.sleep(0.5)\n"
        "    except OSError:\n"
        "        pass\n"
        "    t.close()\n"
    )
    found = service.client.wait({"host": ["udp-entered", "tcp-entered"]}, 2)["entries"]
    assert {e["host"] for e in found} == {"tcp-entered", "udp-entered"}, found
    assert {e["fields"]["source.address"] for e in found} == {"127.0.0.1"}
    time.sleep(2)
    strangers = service.client.query({"host": ["udp-stranger", "tcp-stranger"]}, days=400)
    assert strangers["entries"] == []


def test_restart_keeps_the_entries(service: Service) -> None:
    now = datetime.now(UTC).isoformat()
    line = {"time": now, "host": "restart", "service": "s", "text": "kept"}
    assert service.client.lines([line])[0] == 200
    engine("stop", service.name)
    for attempt in range(10):
        try:
            engine("start", service.name)
            break
        except RuntimeError:  # rootless podman may still hold the port for a moment
            if attempt == 9:
                raise
            time.sleep(1)
    service.wait_ready()
    assert [e["text"] for e in service.client.wait({"host": "restart"}, 1)["entries"]] == ["kept"]


def test_full_disk_budget_drops_the_oldest_days(tmp_path: Path) -> None:
    service = start(tmp_path, LOGS_DISK_BUDGET_BYTES="6000000")
    try:
        now = datetime.now(UTC)
        for age in range(9, -1, -1):
            moment = (now - timedelta(days=age, minutes=1)).isoformat()
            status, answer = service.client.lines(
                [
                    {"time": moment, "host": "h", "service": "s", "text": secrets.token_hex(200)}
                    for _ in range(5000)
                ]
            )
            assert status == 200, answer
        body = window(days=20) | {"by": "host", "step": 86400}

        def days() -> list[str]:
            answer = service.client.ok("/v1/count", service.client.read, body)
            return [c["start"][:10] for c in answer["counts"]]

        expected = [(now - timedelta(days=age, minutes=1)).date().isoformat() for age in range(20)]
        deadline = time.monotonic() + 180
        # Fresh lines become visible after a moment, and the store looks at its budget
        # about once a minute: wait until today is there and the oldest day is gone.
        while time.monotonic() < deadline:
            kept = days()
            if expected[0] in kept and expected[9] not in kept and len(kept) <= 6:
                break
            time.sleep(5)
        # What is left is the newest days, without a gap.
        assert 0 < len(kept) <= 6, kept
        assert kept == sorted(expected[: len(kept)])
    finally:
        remove(service)


def test_refuses_to_start_without_tokens() -> None:
    done = subprocess.run(
        [ENGINE, "run", "--rm", IMAGE], capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 2
    assert "LOGS_WRITE_TOKEN" in done.stderr
