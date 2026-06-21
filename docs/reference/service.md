# Reference — service layer

The `webhook_engine.service` package is the standalone microservice. It is optional
and sits on top of the core library — every route only authenticates, validates,
and delegates to the library.

## `create_app(settings: Settings | None = None) -> FastAPI`

Application factory. Builds the dependency graph in a lifespan handler, mounts the
routers (`/health`, `/ready`, `/v1/emit`, `/v1/subscriptions`), and starts the
background tick loop. Pass an explicit `Settings` for tests; otherwise it is read
from the environment.

## `main() -> None`

CLI entry point (the `webhook-engine` console script). Runs uvicorn with the
factory. Reads host/port/debug from `Settings`.

## `Settings`

Pydantic-settings model, env prefix `WHE_`. `source_key` is required; everything
else has a default. See `.env.example`.

## `build_deps(settings) -> ServiceDeps`

Assembles the Redis connection, delivery store, subscription store, dispatcher,
SSRF guard, and engine. Returns a `ServiceDeps` dataclass placed on `app.state`.

## `RedisSubscriptionStore`

CRUD for subscriptions on Redis; also satisfies `SubscriptionReaderProtocol`
(via `for_event`) and `SecretReaderProtocol` (via `get_secret`). Use
`make_readers(store)` to get the two ABC adapters.

## Routes

| Router | Endpoints |
|---|---|
| `routes/health.py` | `GET /health`, `GET /ready` |
| `routes/emit.py` | `POST /v1/emit` |
| `routes/subscriptions.py` | full subscription CRUD + pause/resume |

## `run_tick_loop(engine, poll_interval_s)`

Coroutine driving `WebhookEngine.tick()` on a fixed cadence until cancelled.
Started in the app lifespan; cancelled and drained on shutdown.
