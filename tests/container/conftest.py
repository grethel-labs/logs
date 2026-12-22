"""Tests against the real container. ``LOGS_TEST_IMAGE`` names the built image,
``LOGS_TEST_ENGINE`` the program that runs it (docker or podman)."""

import os
import secrets
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from client import Client

IMAGE = os.environ.get("LOGS_TEST_IMAGE", "")
ENGINE = os.environ.get("LOGS_TEST_ENGINE", "docker")


def engine(*args: str, check: bool = True) -> str:
    done = subprocess.run([ENGINE, *args], capture_output=True, text=True, check=False)
    if check and done.returncode:
        raise RuntimeError(f"{ENGINE} {args[0]}: {done.stderr[-2000:]}")
    return done.stdout


@dataclass
class Service:
    name: str
    client: Client
    env: dict[str, str]

    def inside(self, code: str) -> str:
        return engine("exec", self.name, "python", "-I", "-c", code)

    def wait_ready(self, seconds: float = 60) -> None:
        deadline = time.monotonic() + seconds
        while True:
            try:
                if self.client.request("/v1/status", self.client.read)[0] == 200:
                    return
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(engine("logs", self.name, check=False)[-3000:])
            time.sleep(0.5)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def start(tmp: Path, **more: str) -> Service:
    name = f"logs-test-{secrets.token_hex(4)}"
    env = {
        "LOGS_WRITE_TOKEN": secrets.token_hex(24),
        "LOGS_READ_TOKEN": secrets.token_hex(24),
        **more,
    }
    port = free_port()
    flags = [f"--env={key}={value}" for key, value in env.items()]
    engine(
        "run", "-d", f"--name={name}", "--read-only", "--tmpfs=/tmp", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", f"--volume={name}-data:/data",
        f"--publish=127.0.0.1:{port}:8444", *flags, IMAGE,
    )  # fmt: skip
    ca = tmp / f"{name}.crt"
    deadline = time.monotonic() + 30
    while True:
        text = engine("exec", name, "logs-service", "connection", check=False)
        if "-----BEGIN CERTIFICATE-----" in text:
            ca.write_text(text[text.index("-----BEGIN CERTIFICATE-----") :])
            break
        if time.monotonic() > deadline:
            raise RuntimeError(engine("logs", name, check=False)[-3000:])
        time.sleep(0.5)
    client = Client(
        f"https://127.0.0.1:{port}", str(ca), env["LOGS_WRITE_TOKEN"], env["LOGS_READ_TOKEN"]
    )
    service = Service(name, client, env)
    service.wait_ready()
    return service


def remove(service: Service) -> None:
    engine("rm", "-f", service.name, check=False)
    engine("volume", "rm", "-f", f"{service.name}-data", check=False)


@pytest.fixture(scope="session", autouse=True)
def _image() -> None:
    if not IMAGE:
        pytest.fail("set LOGS_TEST_IMAGE to the image to test")


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Service]:
    found = start(tmp_path_factory.mktemp("ca"), LOGS_SYSLOG_SOURCES="127.0.0.1")
    yield found
    remove(found)
