# Deployment

## Local

Set the required values in `.env`, then run `docker compose up -d --build`. The port is published on `127.0.0.1:8026` (`HOST_PORT`). The container runs as a non-root user with a read-only root filesystem.

## Release

A push to `main` runs CI, pushes `ghcr.io/uye-ltd/tg-alerter:<sha>`, signs the digest with cosign and promotes it to `latest`. The server executor verifies the identity `https://github.com/uye-ltd/tg-alerter/.github/workflows/deploy.yml@refs/heads/main`.

The server manifest, release group and secrets belong to `infra-ansible`. The service needs a network shared with Grafana, outbound access to `api.telegram.org`, and no published port. Set `TG_ALERTER_HTTP_HOST=0.0.0.0` in the container.

Delivery state is in memory: run a single instance. After a restart, the next change of an active group arrives as a new message.
