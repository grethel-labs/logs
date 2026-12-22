"""Fill a log service with made-up lines over OTLP, to measure it.

    LOGS_WRITE_TOKEN=... LOGS_READ_TOKEN=... \\
        uv run python scripts/load.py https://HOST:8444 --ca ca.crt --lines 1000000 --days 10
"""

import argparse
import os
import random
import time

from client import Client

BATCH = 2000
WORDS = [
    "request", "done", "user", "session", "token", "backup", "volume", "unit", "started", "stopped",
]  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--ca")
    parser.add_argument("--lines", type=int, default=1_000_000)
    parser.add_argument("--days", type=int, default=10)
    args = parser.parse_args()
    client = Client(
        args.url, args.ca, os.environ["LOGS_WRITE_TOKEN"], os.environ["LOGS_READ_TOKEN"]
    )
    started = time.monotonic()
    sent = 0
    now = time.time_ns()
    while sent < args.lines:
        size = min(BATCH, args.lines - sent)
        records = []
        for index in range(sent, sent + size):
            # Oldest first, spread evenly over the days.
            age = (args.days - 1 - index * args.days // args.lines) * 86_400 * 10**9
            records.append(
                {
                    "host": f"host-{index % 10}",
                    "service": f"service-{index % 25}",
                    "severity": random.choice((9, 9, 9, 13, 17)),
                    "time_ns": now - age - random.randrange(10**9 * 60),
                    "text": f"line {index} " + " ".join(random.choices(WORDS, k=12)),
                }
            )
        # One resource per record keeps the helper small; a real sender groups them.
        status, answer = client.otlp(records)
        if status != 200:
            raise SystemExit(f"refused after {sent} lines: {status} {answer[:200]!r}")
        sent += size
    took = time.monotonic() - started
    print(f"{sent} lines in {took:.1f} s ({sent / took:.0f} per second)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
