# Infrastructure

- `src/app/infra/telegram.py` implements `MessageGateway` and the readiness probe with Aiogram's `Bot`. It builds the keyboard; services only say whether a message has buttons, and every edit must say it again.
- `src/app/infra/updates.py` long-polls for `callback_query` without a Dispatcher. Only cancellation may end the loop; advance the offset before handling an update.
- `src/app/infra/storage.py` implements `DeliveryStore` with `sqlite3`. It never raises, logs only error type names, and ignores unknown fields when decoding; give a new field a default for older records.
- `src/app/infra/heartbeat.py` implements `Monitor` with httpx. Its URL is a secret: errors carry only a type name or a status code.
- The readiness check needs only success from `getChat`; an answer with `ok: true` that does not decode passes.
- Flood limits up to `max_retry_wait` are waited out once; other failures raise service errors.
- Errors must not carry request URLs, which contain the bot token or are secret.
