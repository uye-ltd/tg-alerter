# Deployment

- The production image (`Dockerfile`) runs one process and logs to stdout. Delivery state is per process (memory, optionally backed by SQLite at `TG_ALERTER_STATE_PATH` under `/data`), so run one instance; Telegram also allows only one consumer of `getUpdates` per bot. The database contains alert content.
- `compose.yaml` is for local runs and binds to `127.0.0.1:8026`. The server manifest lives in `infra-ansible`.
- Keep `.env` and tokens untracked. Update `docs/deployment.md` and README when deployment instructions change.
