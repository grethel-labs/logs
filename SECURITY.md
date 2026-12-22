# Security policy

This service has no release yet. Please report privately: on the repository page, open
**Security** and choose **Report a vulnerability**, with a redacted reproduction. Never post
credentials or log lines of real systems in an issue. Vulnerabilities of VictoriaLogs or vmauth
themselves go to [VictoriaMetrics](https://github.com/VictoriaMetrics/VictoriaLogs/security).

## What the service defends against, and what not

- Without a token nothing is served. A write token cannot read, a read token cannot write. The
  store's own interfaces (queries, deletion, metrics, profiles) are not reachable from outside.
- Filter values and search text are turned into quoted strings of the query language; a request
  cannot add operators or queries.
- Syslog has no sign-in and no encryption here. Only entered addresses are accepted, and an
  address can be forged on a shared network. Keep the port on a network you trust, or leave
  it off.
- The log store is not tamper-evident: whoever controls the host or holds the write token can
  add entries with any content. Read log lines as foreign text.
- Entries are not encrypted on disk, and secrets in lines are not removed here: the sender
  redacts before it sends.
