# Infrastructure

- `src/app/infra/telegram.py` implements `MessageGateway` and the readiness probe with Aiogram's `Bot`.
- `src/app/infra/storage.py` implements `DeliveryStore` with `sqlite3`. It never raises, logs only error type names, and ignores unknown fields when decoding; give a new field a default for older records.
- Flood limits up to `max_retry_wait` are waited out once; other failures raise service errors.
- Errors must not carry request URLs, which contain the bot token.
