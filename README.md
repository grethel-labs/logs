# logs

**One central log for a fleet: a proven log store behind a token front, with a small contract.**

The container holds [VictoriaLogs](https://github.com/VictoriaMetrics/VictoriaLogs) (the
store), [vmauth](https://docs.victoriametrics.com/victoriametrics/vmauth/) (the front) and a
few hundred lines around them. It is made to fill the `logs` slot of
[OpsTend](https://github.com/grethel-labs/opstend) and runs without it.

- **One way in.** HTTPS with TLS 1.3 only, with its own certificate authority or your files.
  The store listens inside the container only.
- **Two tokens.** One may write, one may read. Neither does the other's job.
- **Standard inputs.** OpenTelemetry (OTLP/HTTP, protobuf), JSON lines, and syslog
  (RFC 5424 and 3164) from entered addresses only, off by default.
- **A contract instead of a query language.** Readers ask with values (host, service, type,
  level, text); the store's own query language is never reachable from outside, so another
  store can stand behind the same contract.
- **A hard budget.** Entries are kept for a number of days and up to a number of bytes; when
  the budget is full, the oldest days go first.

**Status: being built; there is no release and no OpsTend adapter yet.** What was tried, and
what was not, is written in `docs/operations.md`.

| | |
| --- | --- |
| Contract | [docs/contract.md](docs/contract.md) |
| Running it, settings, limits | [docs/operations.md](docs/operations.md) |
| Rules for working here | [AGENTS.md](AGENTS.md) · [CONTRIBUTING.md](CONTRIBUTING.md) |
| Security | [SECURITY.md](SECURITY.md) |

Apache-2.0, see [LICENSE](LICENSE). The packaged programs and their licenses are in
[NOTICE](NOTICE).
