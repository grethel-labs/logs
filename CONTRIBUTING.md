# Contributing

Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
```

The tests against the real container need Docker or Podman:

```sh
docker build -t logs:dev .
LOGS_TEST_IMAGE=logs:dev LOGS_TEST_ENGINE=docker uv run pytest tests/container
```

CI runs exactly these, and CodeQL (`security-extended`) looks at the code and the workflows.
An alert is fixed in the code, not dismissed.

To update a packaged program, change tag and digest of its image in the `Dockerfile` together,
and check `NOTICE`.

Release: every merge to `main` runs the checks; the commit type decides whether there is a
release ([the shared rules](https://github.com/grethel-labs/.github/blob/main/actions/README.md)).
Nobody tags or uploads by hand.
