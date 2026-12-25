# Deployment

- The production image (`Dockerfile`) runs one process and logs to stdout. Delivery state is in memory, so run one instance.
- `compose.yaml` is for local runs and binds to `127.0.0.1:8026`. The server manifest lives in `infra-ansible`.
- Keep `.env` and tokens untracked. Update `docs/deployment.md` and README when deployment instructions change.
