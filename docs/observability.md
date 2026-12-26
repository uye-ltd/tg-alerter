# Observability

Structlog emits JSON logs outside development and console logs in development. Logs contain no alert content, tokens or secrets.

`/live` reports process liveness. `/ready` calls `getMe` at most once per `TG_ALERTER_READINESS_CACHE_TTL` seconds and returns 503 while it fails; it does not check access to the chat. Each failed check logs `readiness_failed` with the error type.

`/metrics` exposes, besides Python and process metrics:

| Metric | Labels | Meaning |
| --- | --- | --- |
| `tg_alerter_alerts_received_total` | `status` | Alerts in authenticated, valid webhooks |
| `tg_alerter_telegram_messages_total` | `outcome` (`sent`, `edited`, `reminded`, `failed`) | Telegram deliveries; an edit with its reply counts once as `edited` |

Set `TG_ALERTER_OTLP_ENDPOINT` to a full OTLP/HTTP traces URL to trace webhook deliveries.
