# webhook-engine ⚡

Durable, signed, per-tenant webhook delivery. Another service writes events into a shared database (Postgres or Mongo); this engine reads them, resolves subscriptions, and delivers signed HTTP webhooks with retries, dead-lettering, and SSRF protection. Usable as a **library** or a standalone **microservice**.

**One-liner — run it instantly, no database, no Docker** (in-memory backend, for dev/eval):

```bash
git clone https://github.com/zlexdev/wehooks-engine && cd wehooks-engine && \
  pip install "asyncbus @ git+https://github.com/zlexdev/asyncbus.git" -e '.[dev]' && \
  WHE_BACKEND=memory WHE_SOURCE_KEY=secret123 webhook-engine      # serves on :8080
```

`asyncbus` is a private dependency — the one-liner installs it from its repo (needs read
access). State is in-process and lost on restart; use Postgres/Mongo for anything real.

**Production — engine + Postgres, fully wired** (the image installs the private `asyncbus`
via a BuildKit secret, so pass a GitHub token):

```bash
GH_TOKEN=$(gh auth token) WHE_SOURCE_KEY=$(openssl rand -hex 32) docker compose up
```

Or install and run against your own database:

```bash
pip install -e ".[pg]"                                   # or ".[mongo]"
python scripts/install.py --backend pg \
    --pg-dsn postgresql+asyncpg://user:pass@host/db       # writes .env
webhook-engine                                           # serves on :8080
```

> ⚠ **This project is largely vibe-coded.** Much of it was generated rather than hand-written and battle-tested. Treat it as a strong starting point, not production-hardened software: read the code, run the tests, and validate the delivery / security paths against your own requirements before relying on it.

## What it does

Your services already write to a database. `webhook-engine` turns that into webhook delivery: a producer inserts an **event row** (predefined schema) into the events table/collection — or POSTs it to `/v1/emit` — and the engine does the rest. It looks up every active subscription for that event, builds one durable delivery per subscriber, signs it (HMAC-SHA256), and POSTs it with exponential-backoff retries and dead-lettering. Everything — events, subscriptions, the delivery queue — lives in one database (all-Postgres or all-Mongo), so there is no extra moving part to operate.

```
producer ──insert event row──►  [ events table ]
                                       │  (engine polls, atomic claim)
                                       ▼
                                EventIngestor ──resolve subs──► [ delivery queue ]
                                                                       │
                                                          dispatcher ──signed POST──► subscriber
```

## Quick start

```bash
# 1. start it (bundles Postgres)
GH_TOKEN=$(gh auth token) WHE_SOURCE_KEY=secret123 docker compose up -d

# 2. register a subscriber (returns a `secret` — store it!)
curl -X POST localhost:8080/v1/subscriptions/create \
  -H 'X-Source-Key: secret123' -H 'Content-Type: application/json' \
  -d '{"owner_id":"acme","url":"https://acme.example/hooks","events":["order.paid"]}'

# 3a. emit over HTTP …
curl -X POST localhost:8080/v1/emit \
  -H 'X-Source-Key: secret123' -H 'Content-Type: application/json' \
  -d '{"event":"order.paid","tenant_id":"acme","data":{"order_id":42}}'

# 3b. … or just let your producer INSERT a row — the engine reads it the same way:
#   INSERT INTO wh_events (event_id, event, tenant_id, schema_version, data, status, created_at)
#   VALUES (gen_random_uuid()::text, 'order.paid', 'acme', '1.0',
#           '{"order_id":42}'::jsonb, 'pending', now());
```

Interactive API docs at `http://localhost:8080/docs`.

## Key concepts

- **Event store** (`BaseEventStore`) — the producer→engine queue. Ships `PgEventStore` and `MongoEventStore`; a producer writes `IncomingEvent` rows/documents, the engine claims them atomically (`FOR UPDATE SKIP LOCKED` / `find_one_and_update`).
- **Ingestor** (`EventIngestor`) — reads claimed events, resolves subscriptions, enqueues one signed delivery per subscriber. Idempotent by `event_id`.
- **Delivery store** (`WebhookDeliveryStoreProtocol`) — durable delivery queue. Postgres, Mongo, and Redis backends.
- **Dispatcher + engine** — sign, POST, classify into sent / retry / dead-letter; a tick loop drains the queue.
- **Signing** (`HmacSigner` / `verify_webhook`) — HMAC-SHA256 with a timestamp; a dependency-free `verify_webhook` helper ships for receivers.
- **SSRF guard** (`UrlSafetyValidator`) — blocks RFC-1918 / link-local targets, re-checked at send time.

## Install options

| Command | Backend |
|---|---|
| `pip install -e ".[pg]"` | all-Postgres profile (`WHE_BACKEND=pg`) |
| `pip install -e ".[mongo]"` | all-Mongo profile (`WHE_BACKEND=mongo`) |
| `pip install -e ".[dev]"` | test + lint toolchain |

> `asyncbus` is a private dependency used only for the optional dead-letter event; the service runs with it disabled. See `Dockerfile` for the PAT-gated install line.

## Deploy

One-liner: `WHE_SOURCE_KEY=$(openssl rand -hex 32) docker compose up -d`.
Scaling, durability, rollback: [docs/runbooks/deploy.md](docs/runbooks/deploy.md).

## Docs

- [Quickstart](docs/usage/quickstart.md) · [Library wiring](docs/usage/library.md) · [Microservice & HTTP API](docs/usage/microservice.md)
- [Reference](docs/reference/) · [Runbooks](docs/runbooks/deploy.md)

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

MIT.
