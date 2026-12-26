# Architecture

The HTTP interface validates a Grafana notification, the services decide whether to send, edit, reply or skip a message, and infrastructure talks to the Bot API.

## Layers

| Layer | Location | Responsibility |
| --- | --- | --- |
| Services | `app/services/` | Alert types, message rendering, delivery rules, readiness, errors and ports |
| HTTP interface | `app/api/` | Webhook models, authentication, routes and status codes |
| Infrastructure | `app/infra/` | Telegram and SQLite adapters for the service ports |
| Composition | `app/main.py`, `app/container.py` | Per-application ownership and cleanup |
| Configuration | `app/config/` | Typed settings |
| Operations | `app/core/` | Logs, metrics and optional traces |

Dependencies follow **HTTP interface → services ← infrastructure**. Services import no Aiogram, aiohttp, Pydantic or settings. `uv run poe lint-imports` enforces the contracts in `pyproject.toml`.

## Delivery

`AlertNotifier` remembers the message ID, text, time of the last sound and last delivered group for up to 1000 groups and serialises deliveries. Memory is the working copy. With `TG_ALERTER_STATE_PATH` set, it is loaded at startup from the `DeliveryStore` port and written through on each change; see [delivery state](deployment.md#delivery-state). An alert is identified by its `fingerprint`, or by its labels when that is empty. Only alerts with the label `severity=critical` notify with sound.

| Situation | Action |
| --- | --- |
| Unknown group, or firing again after resolved | Send; sound if a firing alert is critical |
| An alert fires that was not firing in the last delivered state | Edit and reply; sound if a new alert is critical |
| Whole group resolved | Edit and a silent reply with the duration |
| Any other change | Edit |
| A critical alert is firing and the last sound was at least `TG_ALERTER_REMIND_INTERVAL` seconds ago | Reminder reply with sound |
| Repeat without changes before that | Nothing |
| Telegram refuses the edit | Send instead of the edit and reply, with the same sound rule |
| Telegram unreachable or failing | Keep the state, answer 502 or 503 |

One notification produces at most one reply. A reminder that is due when the group changes joins the reply to that change, unless a new critical alert already sounds. Reminders depend on repeated notifications, so the interval must be shorter than the sender's `repeat_interval`.

The edit comes before the reply, and the state changes after both succeed. When either fails, the next notification repeats the edit, which Telegram accepts for an unchanged text, and the reply.

A request that times out after Telegram accepted it can produce a second message when Grafana notifies again.

Messages are HTML with escaped values, at most 4096 characters. Long fields are truncated, alerts that do not fit are reduced to one line, and the rest are counted. Times use `<tg-time>`, which shows them in the reader's time zone; clients without support show UTC.

## Errors

| Error | Raised when | Response |
| --- | --- | --- |
| `DeliveryError` | Telegram did not accept the request | 502, or 503 with `Retry-After` |
| `EditRejectedError` | Telegram refuses to edit a message | A new message is sent |
