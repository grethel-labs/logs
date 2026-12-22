# The contract

What a client such as OpsTend may rely on, whatever store stands behind it. A service that
passes `scripts/check_contract.py` implements it.

All requests use HTTPS and `Authorization: Bearer <token>`. There are two tokens: **write**
and **read**. A request without a token, or with the wrong kind, is refused (400, 401 or 403)
and changes and shows nothing. Times are ISO 8601 with a zone
(`2026-12-22T08:40:00+01:00`); answers use UTC.

## An entry

| Field | Meaning | In OTLP |
| --- | --- | --- |
| `time` | when it happened | `timeUnixNano` |
| `host` | the machine | resource attribute `host.name` |
| `service` | application, system service or unit | resource attribute `service.name` |
| `type` | short name such as `sign-in.failed`; `service.log` without one | log attribute `opstend.type` |
| `level` | `debug`, `info`, `notice`, `warning`, `error`, `critical`, or `null` | `severityNumber` |
| `text` | the line, at most 4,000 characters in answers | `body` |
| `fields` | further known details, as text | further attributes |

Levels and OpenTelemetry severity numbers: debug 1–8, info 9, notice 10–12, warning 13–16,
error 17, critical 18–24. Syslog severities 7, 6, 5, 4, 3 and 0–2 count as these levels.

## Write

### `POST /v1/logs`

OTLP/HTTP logs, **protobuf** (`application/x-protobuf`); the JSON encoding of OTLP is not
accepted. Send `severityNumber`. Put `host.name` and `service.name` on the resource.
`observedTimeUnixNano` is not kept: a sender that wants the time of receipt sets the attribute
`observed_time`. Entries older than the retention, or more than two days ahead, are dropped by
the store without an error.

### `POST /v1/lines`

JSON lines (one object per line, at most 10,000 lines and 8 MB, with `Content-Length`):

```json
{"time": "2026-12-22T10:00:00Z", "host": "web-1", "service": "sshd",
 "type": "sign-in.failed", "level": "warning", "text": "Failed password for root",
 "fields": {"client.address": "192.0.2.10"}}
```

`time`, `host`, `service` and `text` are needed; `type` is `service.log` and `level` is `info`
without one. `text` is cut to 4,000 characters. The request is taken whole or not at all
(`400` names the first bad line); the answer is `{"accepted": n}`. The service adds the field
`observed_time`.

## Read

### `POST /v1/query`

```json
{"from": "2026-12-21T00:00:00Z", "to": "2026-12-22T00:00:00Z",
 "filters": {"host": "web-1", "type": ["sign-in.failed"], "level": ["warning", "error"],
             "text": "password"},
 "limit": 100}
```

Answer: `{"entries": [...], "more": 0}`, newest first. `from` is included, `to` is not.
`limit` is 1 to 1,000 (default 100); `more` says how many matching entries were not returned.

Filters are all optional and combine with *and*. `host`, `service`, `type` and `level` take one
value or a list (*or*), matched exactly. `text` is one phrase, matched on whole words as it
stands: `fail` does not find `failed`. No value is read as part of a query language; unknown
keys are refused.

### `POST /v1/count`

```json
{"from": "...", "to": "...", "filters": {}, "by": "type", "step": 3600}
```

`by` is `type`, `service` or `host`. With `step` (seconds, 60 to 7 days, at most 1,000 steps)
there is one count per key and step; steps start at multiples of `step` since 1970 UTC.
Answer: `{"counts": [{"key": "sign-in.failed", "count": 3, "start": "..."}]}`; `start` only
with `step`.

### `GET /v1/status`

`healthy`, `retention_days`, `disk_budget_bytes`, and when healthy `disk_used_bytes`,
`disk_free_bytes`, `oldest` (time of the oldest entry, or `null`) and `entries_per_minute`
(average over the last five minutes).

## Errors

`400` the request is not what this document allows, with `{"error": "..."}`; `413` too large;
`503` the store does not answer.
