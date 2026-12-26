# AGENTS.md

A service that receives Grafana alert webhooks on aiohttp and posts them to one Telegram chat, using Aiogram's `Bot` as the API client. It long-polls only for presses of the buttons under its messages; it has no commands and no Dispatcher. On heartbeats it pings an external monitor.

Distribution name: `tg-alerter` | Python package: `app` | Environment prefix: `TG_ALERTER_`

## Load instructions by path

For each area of the task, mirror its repo-relative path under [docs/agents](docs/agents/) and read the matching guide before editing: for `src/app/services/notifier.py`, read the [services guide](docs/agents/src/app/services.md). For any code change, also read [docs/architecture.md](docs/architecture.md); for any Python change, read the [Python style guide](docs/agents/python-style.md). The [Read when](#read-when) table lists every guide.

## Commands

```bash
uv sync --all-groups
uv run poe serve        # needs TG_ALERTER_BOT_TOKEN, TG_ALERTER_CHAT_ID, TG_ALERTER_WEBHOOK_SECRET
uv run poe check        # fmt-check, lint, lint-imports, typecheck, test (95% coverage)
uv run poe quick        # lint, lint-imports, typecheck (no formatting check or tests)
uv run poe test-fast    # pytest without coverage
uv run poe fmt          # ruff format . (rewrites files)
uv run poe audit        # pip-audit over locked dependencies
uv run --group docs properdocs build --strict
```

If the default uv cache is not writable (for example, in an agent sandbox) and dependencies are synced, run `UV_CACHE_DIR=<writable tmp dir> uv run --offline poe check`.

## Change Workflow

- Inspect `git status` before editing. Preserve existing uncommitted changes and limit edits to the requested task.
- When working from an active staged plan in `docs/plans/`, read it before work, implement only the first incomplete stage, append dated evidence, and stop at the stage boundary. Delete a plan once all its stages are done.
- Run `uv run poe check` after application code changes. After documentation source, `properdocs.yml`, or public docstring changes, also run `uv run --group docs properdocs build --strict`.
- The Claude Code hooks in `.claude/` run `ruff format` and `ruff check --fix` on the Python file just edited and, at Stop, run `poe quick` when Python files changed during the turn; they do not replace `poe check`.
- Use non-rewriting checks (`poe fmt-check`, `poe lint`) for verification.
- Report which checks ran, which were skipped, and why.
- When changing public settings, endpoints, or deployment, update README, `.env.example`, and the docs.

## Commit Handoff

- Do not create or amend commits on the user's behalf, except where an active staged plan in `docs/plans/` authorizes it.
- After completing and verifying a meaningful, self-contained part of the work, pause before starting the next part.
- At each pause, send the user a one-line English Conventional Commit message for the completed work.

## Layers

```
main      src/app/main.py        create_app(): bot client and aiohttp server, startup and shutdown
container src/app/container.py   per-application services and tracer
api       src/app/api/           webhook models, authentication, routes
infra     src/app/infra/         Telegram, SQLite and monitor adapters for service ports, polling
services  src/app/services/      delivery and button rules, rendering, readiness, heartbeat, errors, ports
config    src/app/config/        Pydantic Settings, TG_ALERTER_* loading
core      src/app/core/          logging, metrics, optional tracing
```

Dependencies follow HTTP interface → services ← infrastructure. See [docs/architecture.md](docs/architecture.md).

## Invariants

- Do not lower coverage thresholds, disable checks, relax import-linter contracts, or add lint and type suppressions solely to pass CI. Explain necessary suppressions at the affected line.
- A repeated identical payload produces no message, except a reminder about a firing critical alert once `TG_ALERTER_REMIND_INTERVAL` has passed since the last sound.
- Only critical alerts, new or in reminders, notify with sound, and only while nobody muted them. Muting never hides a message.
- A failed delivery answers with a non-2xx status and leaves the group state unchanged.
- An external outage affects `/ready`, not `/live` or process startup; polling recovers by itself.
- Only one process may poll a bot: never add a second `getUpdates` consumer or a webhook.
- Tokens, secrets (the heartbeat URL is one), alert content and names of people stay out of logs.
- Tests never call Telegram; they use the loopback fake in `tests/fakes.py`.
- Code, docs, comments, and commit messages are in English.

## Read when

| Task | Read |
| --- | --- |
| Any code change | [docs/architecture.md](docs/architecture.md) |
| Any Python change | [Python style guide](docs/agents/python-style.md) |
| Working in `src/app/api/` or `src/app/main.py` | [API guide](docs/agents/src/app/api.md) |
| Working in `src/app/services/` | [Services guide](docs/agents/src/app/services.md) |
| Working in `src/app/config/`, settings, `.env.example` | [Config guide](docs/agents/src/app/config.md) |
| Working in `src/app/core/`, logs, metrics, tracing | [Core guide](docs/agents/src/app/core.md) |
| Working in `src/app/infra/` | [Infrastructure guide](docs/agents/src/app/infra.md) |
| Working in `tests/` | [Test guide](docs/agents/tests.md) |
| Working in `docs/`, `properdocs.yml`, or public docstrings | [Docs guide](docs/agents/docs.md) |
| Dependencies, `pyproject.toml`, `uv.lock` | [Dependency guide](docs/agents/pyproject.md) |
| CI, releases, image signing, Dependabot | [GitHub guide](docs/agents/github.md) |
| `Dockerfile`, `compose.yaml` | [Deployment guide](docs/agents/deploy.md) |
