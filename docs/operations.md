# Running it

```sh
docker build -t logs:dev .
docker run -d --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  -v logs-data:/data -p 8444:8444 \
  -e LOGS_WRITE_TOKEN -e LOGS_READ_TOKEN -e LOGS_TLS_NAMES=logs.example.org logs:dev
docker exec <name> logs-service connection     # the address and the certificate authority
```

The service runs as user 10001, writes to `/data` and `/tmp` only, and needs no capability.
`logs-service health` answers 0 when the store and the front run.

## Settings

| Variable | Default | |
| --- | --- | --- |
| `LOGS_WRITE_TOKEN`, `LOGS_READ_TOKEN` | needed | at least 24 characters, different from each other; `..._FILE` reads them from a file |
| `LOGS_RETENTION_DAYS` | 30 | 1 to 3,650 |
| `LOGS_DISK_BUDGET_BYTES` | 20 GB or 5 % of the storage of `/data`, whichever is smaller | the oldest days go first |
| `LOGS_MEMORY_BYTES` | 1 GiB | what the programs aim at; set the container's memory limit as well |
| `LOGS_TLS_NAMES` | none | names and addresses in the certificate the service makes |
| `LOGS_TLS_CERT_FILE`, `LOGS_TLS_KEY_FILE` | none | your own certificate instead |
| `LOGS_PORT` | 8444 | |
| `LOGS_SYSLOG_SOURCES` | empty: syslog off | IP addresses, comma separated, at most 64; no networks |
| `LOGS_SYSLOG_PORT` | 5514 | TCP and UDP, no TLS |
| `LOGS_SYSLOG_TIMEZONE` | `UTC` | for RFC 3164 lines, which carry no zone |

## Limits to know

- The disk budget is checked about once a minute, so it can be exceeded for that long. Whole
  days are removed, and the current day is never removed: a budget smaller than one day of
  lines is not held.
- Lines older than the retention are dropped by the store without an error to the sender
  (a device with a wrong clock shows nothing). `/v1/lines` refuses them with an error.
- A token also works as the user name of HTTP basic authentication with an empty password
  (vmauth does that).
- Syslog keeps the sender's address in the field `source.address`; `host` is what the sender
  calls itself. Behind a network that rewrites source addresses, the entered addresses do not
  match.
- The data directory is one folder per day; a backup of finished days is a copy of them. The
  authority's key is in `/data/tls`.

## Another store

Only `src/logs_service/victorialogs.py` knows VictoriaLogs: the query language, the field
names and the flags, behind the class surface `api.Store`. The front's route for OTLP comes
from there too. Another store is another such module; the contract and its check stay.

## Tried

In a container with rootless Podman on one amd64 machine:

- The tests in `tests/container`: access per token, OTLP and JSON lines in and query out,
  counts, hostile search texts, syslog from an entered and from another address (sent from
  inside the container), restart, a full disk budget.
- 1,000,000 made-up lines over OTLP (`scripts/load.py`, 10 days, 6 s): queries through the
  front answered in under 0.1 s, the data took 25 MB (made-up lines compress far better than
  real ones), the store's process used 355 MB of memory, the front 18 MB.
- After stop and start all lines were there. With a budget of 12 MB the oldest six of the ten
  days were removed and four stayed.
- TLS 1.3 with the post-quantum group `X25519MLKEM768` (OpenSSL 3.5 as the client).

## Not tried

- arm64 (the release builds it, no test runs it), Docker outside CI, a real fleet, syslog from
  a real device or through a published port, a lasting load, a full file system, renewing the
  certificate after years, `podman restart` of a rootless container (on the test machine it
  failed to bind the published port again; stop and start worked).
