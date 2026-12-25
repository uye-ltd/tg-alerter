# Infrastructure

- `src/app/infra/telegram.py` implements `MessageGateway` and the readiness probe with Aiogram's `Bot`.
- Flood limits up to `max_retry_wait` are waited out once; other failures raise service errors.
- Errors must not carry request URLs, which contain the bot token.
