# Architecture

The HTTP interface validates a Grafana notification, the services decide whether to send, edit or skip a message, and infrastructure talks to the Bot API.

## Layers

| Layer | Location | Responsibility |
| --- | --- | --- |
| Services | `app/services/` | Alert types, message rendering, delivery rules, readiness, errors and ports |
| HTTP interface | `app/api/` | Webhook models, authentication, routes and status codes |
| Infrastructure | `app/infra/` | Telegram adapter for the service ports |
| Composition | `app/main.py`, `app/container.py` | Per-application ownership and cleanup |
| Configuration | `app/config/` | Typed settings |
| Operations | `app/core/` | Logs, metrics and optional traces |

Dependencies follow **HTTP interface → services ← infrastructure**. Services import no Aiogram, aiohttp, Pydantic or settings. `uv run poe lint-imports` enforces the contracts in `pyproject.toml`.

## Delivery

`AlertNotifier` remembers the message ID and text of up to 1000 groups and serialises deliveries.

| Situation | Action |
| --- | --- |
| Unknown group | Send |
| Same rendered text | Nothing |
| Changed or resolved group | Edit |
| Firing again after resolved | Send |
| Telegram refuses the edit | Send |
| Telegram unreachable or failing | Keep the state, answer 502 or 503 |

A request that times out after Telegram accepted it can produce a second message when Grafana notifies again.

The message is HTML with escaped values, at most 4096 characters; long fields are truncated and alerts that do not fit are counted.

## Errors

| Error | Raised when | Response |
| --- | --- | --- |
| `DeliveryError` | Telegram did not accept the request | 502, or 503 with `Retry-After` |
| `EditRejectedError` | Telegram refuses to edit a message | A new message is sent |
