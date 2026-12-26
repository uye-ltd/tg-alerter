# Observability

Structlog emits JSON logs outside development and console logs in development. Logs contain no alert content, names of people, tokens or secrets.

Events about buttons:

| Event | Meaning |
| --- | --- |
| `button_pressed` | A press from the alert chat was processed, with its `action` |
| `mark_edit_failed` | A press was recorded, but its message was not edited |
| `press_failed` | A press was not processed because of an unexpected error |
| `polling_failed` | Polling for presses failed; logged once per outage with the error type. `TelegramConflictError` means a webhook or a second consumer of `getUpdates` |
| `polling_recovered` | Polling works again |
| `update_skipped` | An update could not be decoded |

`/live` reports process liveness. `/ready` calls `getChat` for `TG_ALERTER_CHAT_ID` at most once per `TG_ALERTER_READINESS_CACHE_TTL` seconds and returns 503 while it fails, which covers a rejected token, an unknown chat and a bot removed from a private chat. It does not check the right to post (for example, in a channel), and a bot that left a public chat can still read it; polling is not checked either. A successful answer whose fields cannot be decoded counts as success. Each failed check logs `readiness_failed` with the error type.

Events about the heartbeat:

| Event | Meaning |
| --- | --- |
| `monitor_ping_failed` | The monitor did not accept a ping; `reason` is the error type or the HTTP status |

A heartbeat without a ping because Telegram is unreachable is counted, and the failed check logs `readiness_failed`. The heartbeat URL is never logged: the `httpx` and `httpcore` loggers, which record request URLs, are limited to warnings at every `TG_ALERTER_LOG_LEVEL`.

`/metrics` exposes, besides Python and process metrics:

| Metric | Labels | Meaning |
| --- | --- | --- |
| `tg_alerter_alerts_received_total` | `status` | Alerts in authenticated, valid webhooks |
| `tg_alerter_messages_total` | `outcome` (`sent`, `duplicate`, `rejected`, `failed`) | Authenticated requests to `POST /messages` |
| `tg_alerter_telegram_messages_total` | `outcome` (`sent`, `edited`, `reminded`, `failed`) | Telegram deliveries; an edit with its reply counts once as `edited`, and edits after button presses are not counted |
| `tg_alerter_heartbeats_total` | `outcome` (`ok`, `telegram_unavailable`, `monitor_failed`) | Authenticated heartbeats while `TG_ALERTER_HEARTBEAT_URL` is set |

Set `TG_ALERTER_OTLP_ENDPOINT` to a full OTLP/HTTP traces URL to trace webhook deliveries.
