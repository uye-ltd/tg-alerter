# tg-alerter

Receives Grafana alert webhooks and posts them to one Telegram chat.

- One message per alert group (`groupKey`). Changes and resolution edit that message; resolved alerts are struck through and marked ✅. A group that fires again after resolving gets a new message.
- Telegram does not notify about edits, so new alerts in a group and the resolution of the whole group are also announced in a reply.
- Only alerts with the label `severity=critical` notify with sound; everything else is delivered silently.
- With `TG_ALERTER_STATE_PATH` set, delivery state survives restarts; without it state is kept in memory and a restart forgets the posted messages. When Telegram refuses an edit, a new message is sent. The database contains alert content. Run a single instance either way. See [deployment](docs/deployment.md#delivery-state).
- A repeated identical payload sends nothing, unless a critical alert is still firing and `TG_ALERTER_REMIND_INTERVAL` seconds (3 hours by default) have passed since the last sound: then a reminder with sound is sent. The interval must be shorter than the sender's `repeat_interval`, because reminders are sent only when a notification arrives.
- A firing message has three buttons. The bot receives presses by long polling; it has no commands and reads no messages.
  - "Take it" shows who took the alerts that are firing now and stops their reminders until they resolve.
  - "Mute 1h" and "Mute till 09:00" (`TG_ALERTER_TIMEZONE`, UTC by default) make the alerts that are firing now silent until then, also if they resolve and fire again. Messages still arrive. The latest press decides; there is no unmute button.
  - An alert that joins the group later is neither taken nor muted.
  - Anyone in the chat can press the buttons.
- The bot must have no webhook and no other consumer of `getUpdates`, including a second instance of this service. See [deployment](docs/deployment.md#single-instance).

## Endpoints

| Route | Purpose |
| --- | --- |
| `POST /grafana` | Grafana webhook, authenticated with `Authorization: Bearer <secret>` |
| `GET /live` | Process liveness |
| `GET /ready` | Telegram accepted the bot token at the last check (cached for `TG_ALERTER_READINESS_CACHE_TTL` seconds) |
| `GET /metrics` | Prometheus metrics |

`POST /grafana` answers 200 (`sent`, `edited`, `reminded` or `unchanged`; an edit with a reply is `edited`), 400 (invalid body), 401, 413 (body above `TG_ALERTER_MAX_BODY_BYTES`), 502 (Telegram failed) or 503 with `Retry-After` (Telegram flood limit longer than `TG_ALERTER_MAX_RETRY_WAIT`).

## Run

```bash
uv sync --all-groups --locked
uv run pre-commit install
cp .env.example .env    # set the three required values
uv run poe serve        # http://127.0.0.1:8000
```

Or in Docker, published on `127.0.0.1:8026`:

```bash
docker compose up -d --build
```

## Credentials

### `TG_ALERTER_BOT_TOKEN`

1. Open [@BotFather](https://t.me/BotFather) in Telegram and send `/newbot`.
2. Enter a display name and a username ending in `bot`.
3. Copy the token (`123456:ABC...`) into `.env` or the deployment secrets.
4. To rotate a leaked token, send `/revoke` to BotFather and update the value.

### `TG_ALERTER_CHAT_ID`

1. Stop the service if it already runs with this bot: Telegram allows one `getUpdates` consumer.
2. Add the bot to the group, or to the channel as an administrator that can post.
3. Run the following once. Telegram remembers `allowed_updates` from the last call, and the service asks only for button presses, so messages sent before this call may be missing.

   ```bash
   curl "https://api.telegram.org/bot$TG_ALERTER_BOT_TOKEN/getUpdates" \
     --data-urlencode 'allowed_updates=["message","channel_post"]'
   ```

4. Send a message in the chat that mentions the bot, or a command such as `/start@your_bot`.
5. Run the command again and read `message.chat.id` (`channel_post.chat.id` for a channel). Group IDs are negative; supergroup and channel IDs start with `-100`.
6. For a forum topic, also set `TG_ALERTER_MESSAGE_THREAD_ID` to the `message_thread_id` of a message sent in that topic.

If the result is empty, remove the bot from the chat, add it again and repeat. The error `Conflict` means that the service still runs or that the bot has a webhook; remove a webhook with the `deleteWebhook` method. The service restores its own `allowed_updates` when it starts.

### `TG_ALERTER_WEBHOOK_SECRET`

1. Generate it with `openssl rand -hex 32` (at least 16 printable ASCII characters, no spaces).
2. Set it for the service.
3. In Grafana, create a Webhook contact point with URL `http://tg-alerter:8000/grafana`, leave the scheme as `Bearer` and put the secret in "Authorization Header Credentials".
4. To rotate it, change both sides.

Keep `.env` and secrets untracked.

## Try it

```bash
curl -i http://127.0.0.1:8000/grafana \
  -H "Authorization: Bearer $TG_ALERTER_WEBHOOK_SECRET" \
  -H 'Content-Type: application/json' \
  -d '{
    "groupKey": "{}/{}:{alertname=\"StreamDown\"}",
    "status": "firing",
    "alerts": [{
      "status": "firing",
      "labels": {"alertname": "StreamDown", "severity": "critical", "service": "uyecast"},
      "annotations": {"summary": "uyecast stopped producing the stream"},
      "startsAt": "2026-01-01T12:00:00Z",
      "generatorURL": "https://grafana.example.com/alerting/list"
    }]
  }'
```

Repeat with both `status` values set to `resolved` to edit the message and get a reply. Use port 8026 for the Compose run.

## Grafana notes

Only Grafana-managed alert rules reach Grafana contact points; Prometheus data source-managed rules do not. Grafana does not retry a failed webhook immediately; it notifies again at the next group evaluation (`group_interval`).

The link in a message is the first usable one of `panelURL`, `dashboardURL`, the annotation `dashboard_url` and `generatorURL`. Links whose host has no dot, such as `http://prometheus:9090`, are left out.

`POST /grafana` also accepts the webhook payload of Prometheus Alertmanager (version 4).

## Development

```bash
uv run poe check    # format, lint, import contracts, types, tests with 95% coverage
uv run poe audit
uv run --group docs properdocs build --strict
```

See [architecture](docs/architecture.md), [deployment](docs/deployment.md) and [observability](docs/observability.md). Commits follow [Conventional Commits](https://www.conventionalcommits.org/).

## Release

A push to `main` runs `.github/workflows/deploy.yml`: CI, build of `ghcr.io/uye-ltd/tg-alerter:<sha>`, keyless cosign signature, then promotion to `latest`. The signature identity is `https://github.com/uye-ltd/tg-alerter/.github/workflows/deploy.yml@refs/heads/main`.
