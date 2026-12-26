# HTTP interface and application lifecycle

- `src/app/api/` holds the webhook models, the routes and the bearer check. Keep handlers thin; rules live in `services/`.
- Authenticate before reading the body and compare secrets with `hmac.compare_digest`.
- The webhook models ignore unknown fields, so new Grafana versions do not break delivery.
- Metric labels take values from closed sets only, never alert labels.
- `src/app/main.py` defines `create_app()`, which owns the bot client, the HTTP server, the polling task, startup and shutdown. Polling stops before the HTTP server, the store and the bot session close.
