# Deployment

## Local

Set the required values in `.env`, then run `docker compose up -d --build`. The port is published on `127.0.0.1:8026` (`HOST_PORT`). The container runs as a non-root user with a read-only root filesystem.

## Release

A push to `main` runs CI, pushes `ghcr.io/uye-ltd/tg-alerter:<sha>`, signs the digest with cosign and promotes it to `latest`. The server executor verifies the identity `https://github.com/uye-ltd/tg-alerter/.github/workflows/deploy.yml@refs/heads/main`.

The server manifest, release group and secrets belong to `infra-ansible`. The service needs a network shared with Grafana, outbound access to `api.telegram.org` and, with `TG_ALERTER_HEARTBEAT_URL`, to the monitor (proxy environment variables are ignored), and no published port. The monitor must not run on the same server. Set `TG_ALERTER_HTTP_HOST=0.0.0.0` in the container.

## Single instance

Run one instance per bot:

- Telegram allows one consumer of `getUpdates`. A second instance, or any other program that polls the same bot, makes calls fail with 409 `Conflict`, so button presses are delayed or lost.
- Delivery state is not shared between processes. Another instance would post its own messages and not know the buttons of the first.

The bot must have no webhook: `getUpdates` fails while one is set. Remove it with the Bot API method `deleteWebhook`. During an update, stop the old instance before starting the new one. A conflict is logged as `polling_failed`, and polling continues when it ends; alerts are still delivered meanwhile.

## Delivery state

`TG_ALERTER_STATE_PATH` names an SQLite file that keeps delivery state across restarts. Without it, state stays in memory, and after a restart the next notification of a group arrives as a new message. Compose sets `/data/state.db` on the named volume `state`; the image provides `/data` owned by UID 10001 but does not set the variable. The parent directory must exist and be writable, because SQLite creates its journal there. A bind mount must be writable by UID 10001.

The file contains alert content (labels, annotations, links and message texts) and the names of people who took alerts. It is created with mode 0600; protect its volume and backups accordingly.

Database failures never block startup or delivery. The service logs the error type and continues in memory, and tries the database again on the next write. A record that could not be written keeps its previous value until that group is notified again, so a restart before then can repeat a reply. A corrupt database is moved to `<name>.corrupt`, replacing an earlier one, and a new database is started.

## Messages of other services

For `POST /messages` set `TG_ALERTER_MESSAGES_SECRET` and give the sending service a network shared with this one. The keys of posted messages stay in memory even with `TG_ALERTER_STATE_PATH`, so a repeat after a restart is posted again.
