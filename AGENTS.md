# Working in logs

- Inspect and preserve existing work before edits. Keep claims aligned with tested behaviour.
- This repository is public: no internal addresses, host names, machine numbers or names of
  people, no secrets, and no example token that looks real.
- Pin every image by version and digest, every action by commit.
- Everything from outside is a value. The store's query language is written only in
  `src/logs_service/victorialogs.py`; nothing else knows the store.
- Never log tokens or entries. Never publish a port without TLS, never widen what a token may do.
- Scanner findings are fixed in the code, not dismissed.
- Before every push:
  `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest`,
  and for changes of the image: build it and run `pytest tests/container`
  ([CONTRIBUTING.md](CONTRIBUTING.md)).
- The pull request title is a Conventional Commit (`feat:`, `fix:`, `docs:` ...): squash-merged,
  it is the changelog entry and decides the release.
