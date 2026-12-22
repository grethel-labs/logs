"""Syslog from network devices. Syslog has no sign-in, so only entered addresses are let
through; each one goes to its own listener of the store, which marks its lines with that
address (``source.address``). Everything else is closed or dropped, and counted."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import socket
import threading
from typing import Any

PER_SOURCE = 8  # open connections
log = logging.getLogger("logs_service.syslog")


def normalised(address: str) -> str:
    parsed = ipaddress.ip_address(address.split("%", maxsplit=1)[0])
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
        return str(parsed.ipv4_mapped)
    return str(parsed)


class Relay:
    def __init__(self, backends: dict[str, int], port: int, listen: str = "::") -> None:
        self.backends = backends  # sender address -> loopback port of the store
        self.port = port
        self.listen = listen
        self.refused = 0
        self._open: dict[str, int] = {}
        self._servers: list[asyncio.Server | asyncio.DatagramTransport] = []
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _refuse(self, address: str) -> None:
        self.refused += 1
        # One line for the first and then every thousandth: a storm must not fill the log.
        if self.refused % 1000 == 1:
            log.warning("syslog from %s refused (%d refused so far)", address, self.refused)

    def _socket(self, kind: socket.SocketKind) -> socket.socket:
        family = socket.AF_INET6 if ":" in self.listen else socket.AF_INET
        sock = socket.socket(family, kind)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.listen, self.port))
        return sock

    async def _tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        address = normalised(writer.get_extra_info("peername")[0])
        backend = self.backends.get(address)
        if backend is None or self._open.get(address, 0) >= PER_SOURCE:
            self._refuse(address)
            writer.close()
            return
        self._open[address] = self._open.get(address, 0) + 1
        try:
            _, out = await asyncio.open_connection("127.0.0.1", backend)
            try:
                while data := await reader.read(65536):
                    out.write(data)
                    await out.drain()
            finally:
                out.close()
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            self._open[address] -= 1
            writer.close()

    async def _start(self) -> None:
        relay = self

        class Datagrams(asyncio.DatagramProtocol):
            def __init__(self) -> None:
                self.out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.out.setblocking(False)

            def connection_lost(self, exc: Exception | None) -> None:
                self.out.close()

            def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
                address = normalised(addr[0])
                backend = relay.backends.get(address)
                if backend is None:
                    relay._refuse(address)
                    return
                with contextlib.suppress(OSError):
                    self.out.sendto(data, ("127.0.0.1", backend))

        self._servers.append(
            await asyncio.start_server(self._tcp, sock=self._socket(socket.SOCK_STREAM))
        )
        transport, _ = await self._loop.create_datagram_endpoint(
            Datagrams, sock=self._socket(socket.SOCK_DGRAM)
        )
        self._servers.append(transport)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._start())
        except OSError as error:
            self._error = error
            return
        finally:
            self._ready.set()
        self._loop.run_forever()

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(10)
        if self._error:
            raise self._error

    def stop(self) -> None:
        async def shut_down() -> None:
            for server in self._servers:
                server.close()
            for task in asyncio.all_tasks() - {asyncio.current_task()}:
                task.cancel()
            await asyncio.sleep(0)  # let the transports report that they are closed

        if self._thread.is_alive():
            asyncio.run_coroutine_threadsafe(shut_down(), self._loop).result(5)
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(5)
        self._loop.close()
