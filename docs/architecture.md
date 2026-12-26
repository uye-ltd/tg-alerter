# Architecture

The HTTP interface validates a Grafana notification, the services decide whether to send, edit, reply or skip a message, and infrastructure talks to the Bot API. Button presses arrive by long polling and pass through the same services. A heartbeat of the alert sender is passed on to an external monitor.

## Layers

| Layer | Location | Responsibility |
| --- | --- | --- |
| Services | `app/services/` | Alert types, message rendering, delivery and button rules, readiness, heartbeat, errors and ports |
| HTTP interface | `app/api/` | Webhook models, authentication, routes and status codes |
| Infrastructure | `app/infra/` | Telegram, SQLite and monitor adapters for the service ports, polling for button presses |
| Composition | `app/main.py`, `app/container.py` | Per-application ownership and cleanup |
| Configuration | `app/config/` | Typed settings |
| Operations | `app/core/` | Logs, metrics and optional traces |

Dependencies follow **HTTP interface → services ← infrastructure**. Services import no Aiogram, aiohttp, httpx, Pydantic or settings. `uv run poe lint-imports` enforces the contracts in `pyproject.toml`.

## Delivery

`AlertNotifier` remembers the message ID, text, time of the last sound, last delivered group and button marks for up to 1000 groups and serialises deliveries. Memory is the working copy. With `TG_ALERTER_STATE_PATH` set, it is loaded at startup from the `DeliveryStore` port and written through on each change; see [delivery state](deployment.md#delivery-state). An alert is identified by its `fingerprint`, or by its labels when that is empty. Only alerts with the label `severity=critical` that are not muted notify with sound; the table calls them critical.

| Situation | Action |
| --- | --- |
| Unknown group, or firing again after resolved | Send; sound if a firing alert is critical |
| An alert fires that was not firing in the last delivered state | Edit and reply; sound if a new alert is critical |
| Whole group resolved | Edit and a silent reply with the duration |
| Any other change | Edit |
| A critical alert that nobody took is firing and the last sound was at least `TG_ALERTER_REMIND_INTERVAL` seconds ago | Reminder reply with sound |
| Repeat without changes before that | Nothing |
| Telegram refuses the edit | Send instead of the edit and reply, with the same sound rule |
| Telegram unreachable or failing | Keep the state, answer 502 or 503 |

One notification produces at most one reply. A reminder that is due when the group changes joins the reply to that change, unless a new critical alert already sounds. Reminders depend on repeated notifications, so the interval must be shorter than the sender's `repeat_interval`.

The edit comes before the reply, and the state changes after both succeed. When either fails, the next notification repeats the edit, which Telegram accepts for an unchanged text, and the reply.

A request that times out after Telegram accepted it can produce a second message when Grafana notifies again.

Messages are HTML with escaped values, at most 4096 characters. Long fields are truncated, alerts that do not fit are reduced to one line, and the rest are counted. Times use `<tg-time>`, which shows them in the reader's time zone; clients without support show UTC.

## Buttons

The message of a firing group has the buttons "Take it", "Mute 1h" and "Mute till 09:00"; replies and resolved messages have none. `callback_data` holds only the action (`ack`, `mute:1h`, `mute:morning`), and the group is found by the message ID. Anyone in the chat can press.

| Press | Effect on the alerts that are firing now | Ends |
| --- | --- | --- |
| Take it | The message shows the name; no reminders | When the alert or the group resolves |
| Mute | Every delivery is silent, reminders are skipped, the message shows the end time | At that time, even if the alert resolves and fires again |

- An alert that joins later is neither taken nor muted. When a mark covers only some firing alerts, the message shows how many.
- The latest press replaces the name, and the mutes of the alerts it covers.
- An expired mute is dropped, and its line removed, at the next notification or press.
- "Till 09:00" is the next 09:00 in `TG_ALERTER_TIMEZONE`.
- A press on a message that is unknown or resolved answers "This alert is no longer tracked".
- Presses and notifications share one lock and one state. A press is recorded before the edit; if the edit fails or is refused, the next notification edits the message or sends a new one. A press itself never sends a message.
- While a delivery is unfinished, a press applies to the newer group, which the message may already show.

`UpdatePoller` requests one update at a time, so that an update that cannot be decoded is skipped alone. Presses from other chats are answered without text. After a failure it waits 5 seconds, or `retry_after` if that is longer, and polls again.

## Heartbeat

`Heartbeat` asks `Readiness` for its cached `getChat` result and, when it succeeds, calls the `Monitor` port. `HttpMonitor` sends one GET without following redirects, ignores proxy variables of the environment and gives up after 5 seconds, so an answer takes at most `TG_ALERTER_READINESS_TIMEOUT` plus 5 seconds. The cache (60 seconds by default) is short against a heartbeat every 5 minutes. Without `TG_ALERTER_HEARTBEAT_URL` there is no monitor client and `POST /heartbeat` answers 404.

## Messages

`POST /messages` takes a short message of another service: `api/messages.py` checks it, `services/messages.py` escapes and posts it once per key (the latest 1000, in memory), at most 20 a minute. It shares the gateway and the chat with the alerts and nothing else; its route and secret are apart from the webhook's.

## Errors

| Error | Raised when | Response |
| --- | --- | --- |
| `DeliveryError` | Telegram did not accept the request | 502, or 503 with `Retry-After` |
| `EditRejectedError` | Telegram refuses to edit a message | A new message is sent |
| `MonitorError` | The heartbeat monitor did not accept a ping | 502 |
