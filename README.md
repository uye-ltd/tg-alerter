# tg-alerter

Receives Grafana alert webhooks and posts them to one Telegram chat, and takes short messages of other services.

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
- With `TG_ALERTER_HEARTBEAT_URL` set, the service is part of a dead man's switch: an external monitor alerts people when the pings stop. See [heartbeat](#heartbeat).
- The bot must have no webhook and no other consumer of `getUpdates`, including a second instance of this service. See [deployment](docs/deployment.md#single-instance).

## Endpoints

| Route | Purpose |
| --- | --- |
| `POST /grafana` | Grafana webhook, authenticated with `Authorization: Bearer <secret>` |
| `POST /heartbeat` | Ping the external monitor while Telegram is reachable; same authentication, body ignored |
| `POST /messages` | A message of another service, behind `TG_ALERTER_MESSAGES_SECRET`; see [Messages](#messages) |
| `GET /live` | Process liveness |
| `GET /ready` | Telegram accepted the token and returned the chat (`getChat`) at the last check (cached for `TG_ALERTER_READINESS_CACHE_TTL` seconds); it does not prove the right to post there |
| `GET /metrics` | Prometheus metrics |

`POST /grafana` answers 200 (`sent`, `edited`, `reminded` or `unchanged`; an edit with a reply is `edited`), 400 (invalid body), 401, 413 (body above `TG_ALERTER_MAX_BODY_BYTES`), 502 (Telegram failed) or 503 with `Retry-After` (Telegram flood limit longer than `TG_ALERTER_MAX_RETRY_WAIT`).

`POST /heartbeat` answers 200 (`ok`), 401, 404 (`TG_ALERTER_HEARTBEAT_URL` is unset), 413, 502 (the monitor failed or did not answer with 2xx) or 503 (Telegram is not reachable, so no ping was sent).

## Heartbeat

A broken alerting chain is silent. To notice it, Prometheus keeps one alert firing all the time, Alertmanager posts it to `POST /heartbeat`, and the service pings an external monitor such as [healthchecks.io](https://healthchecks.io), which alerts people when the pings stop. See [`TG_ALERTER_HEARTBEAT_URL`](#tg_alerter_heartbeat_url) for the monitor.

The service does not ping on its own: pings come only when something posts to `/heartbeat`. A rule and a route for it:

```yaml
# Prometheus rule
groups:
  - name: meta
    rules:
      - alert: Watchdog
        expr: vector(1)
```

```yaml
# Alertmanager
route:
  routes:
    - matchers: ['alertname="Watchdog"']
      receiver: tg-alerter-heartbeat
      group_wait: 0s
      group_interval: 1m
      repeat_interval: 5m
receivers:
  - name: tg-alerter-heartbeat
    webhook_configs:
      - url: http://tg-alerter:8000/heartbeat
        send_resolved: false
        http_config:
          authorization:
            credentials_file: /etc/alertmanager/tg-alerter-secret  # the webhook secret
```

Put the route before any route that also matches `Watchdog`, so that the alert is not posted to the chat.

A ping shows that the chain up to the service works and that `getChat` succeeded within the last `TG_ALERTER_READINESS_CACHE_TTL` seconds. It does not show that the bot may post in the chat (for example, a channel where it is no longer an administrator), and a public chat can be read by a bot that has left it.

## Messages

For notices that are not alerts, as "a long job has finished". The route exists only when `TG_ALERTER_MESSAGES_SECRET` is set.

```bash
curl -i http://127.0.0.1:8000/messages \
  -H "Authorization: Bearer $TG_ALERTER_MESSAGES_SECRET" \
  -H 'Content-Type: application/json' \
  -d '{"key": "1f0c", "title": "Job finished", "text": "All went well.", "url": "https://app.example.com/jobs/1", "silent": true}'
```

| Field | Rules |
| --- | --- |
| `key` | Required, up to 128 characters. A key that was posted is not posted again, whatever comes with it |
| `title` | Required, up to 200 characters; shown in bold |
| `text` | Up to 2000 characters, plain; escaped for Telegram |
| `url` | Optional https URL without credentials, up to 500 characters; shown as "Open" |
| `silent` | `true` posts without sound; default `false` |

Other fields and control characters except line breaks and tabs are refused. The body is at most 16 KiB.

| Answer | Meaning |
| --- | --- |
| 200 `sent` or `duplicate` | Done |
| 400, 413 | This body will never be accepted |
| 401 | Wrong secret |
| 404 | No secret is set |
| 502, 503 with `Retry-After` | Telegram failed or limits the rate, or 20 messages were posted within a minute: send again later with the same key |

The latest 1000 keys are kept in memory, so a repeat after a restart is posted again.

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

### `TG_ALERTER_HEARTBEAT_URL`

Optional. The URL is a secret: anyone who has it can keep the check green.

1. Create a check in [healthchecks.io](https://healthchecks.io) or a compatible monitor, with a period of 10 minutes and a grace time of 10 minutes.
2. Let the monitor notify through a channel that depends neither on this bot nor on this server, such as email.
3. Copy the ping URL into `.env` or the deployment secrets and restart the service.
4. To rotate a leaked URL, create a new check or a new ping URL, update the value, restart and delete the old one.

Keep `.env` and secrets untracked.

### `TG_ALERTER_MESSAGES_SECRET`

1. Generate another one with `openssl rand -hex 32`; it must differ from the webhook secret.
2. Set it for the service and for the service that posts to `http://tg-alerter:8000/messages`.
3. To rotate it, change both sides.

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
