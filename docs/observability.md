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

`/live` reports process liveness. `/ready` calls `getMe` at most once per `TG_ALERTER_READINESS_CACHE_TTL` seconds and returns 503 while it fails; it does not check access to the chat or polling. Each failed check logs `readiness_failed` with the error type.

`/metrics` exposes, besides Python and process metrics:

| Metric | Labels | Meaning |
| --- | --- | --- |
| `tg_alerter_alerts_received_total` | `status` | Alerts in authenticated, valid webhooks |
| `tg_alerter_telegram_messages_total` | `outcome` (`sent`, `edited`, `reminded`, `failed`) | Telegram deliveries; an edit with its reply counts once as `edited`, and edits after button presses are not counted |

Set `TG_ALERTER_OTLP_ENDPOINT` to a full OTLP/HTTP traces URL to trace webhook deliveries.
