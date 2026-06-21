"""One-command installer — writes a ready-to-run ``.env``.

Picks a backend (PG or Mongo), fills connection + table/collection names, and
generates a strong ``WHE_SOURCE_KEY`` if none is given. Table/collection names
default to a unique timestamped suffix (``wh_events_<tshex>``) so the engine
never collides with another project sharing the same database.

Examples
--------
    python scripts/install.py --backend pg \
        --pg-dsn postgresql+asyncpg://user:pass@db:5432/app
    python scripts/install.py --backend mongo \
        --mongo-dsn mongodb://db:27017 --mongo-db app --prefix orders_hooks

The defaults are runnable as-is against a local PG/Mongo. After it writes
``.env``, start the service with:  webhook-engine
"""

from __future__ import annotations

import argparse
import secrets
import sys
import time
from pathlib import Path


def _ts_hex() -> str:
    return f"{int(time.time()):x}"


def _build_env(args: argparse.Namespace) -> dict[str, str]:
    suffix = args.suffix or _ts_hex()
    prefix = args.prefix
    source_key = args.source_key or secrets.token_hex(32)

    env: dict[str, str] = {
        "WHE_BACKEND": args.backend,
        "WHE_SOURCE_KEY": source_key,
        "WHE_HOST": args.host,
        "WHE_PORT": str(args.port),
    }

    if args.backend == "pg":
        env.update(
            {
                "WHE_PG_DSN": args.pg_dsn,
                "WHE_PG_EVENTS_TABLE": args.pg_events_table or f"{prefix}_events_{suffix}",
                "WHE_PG_SUBSCRIPTIONS_TABLE": f"{prefix}_subscriptions_{suffix}",
                "WHE_PG_DELIVERIES_TABLE": f"{prefix}_deliveries_{suffix}",
                "WHE_PG_ATTEMPTS_TABLE": f"{prefix}_delivery_attempts_{suffix}",
            }
        )
    elif args.backend == "mongo":
        env.update(
            {
                "WHE_MONGO_DSN": args.mongo_dsn,
                "WHE_MONGO_DB": args.mongo_db,
                "WHE_MONGO_EVENTS_COLLECTION": args.mongo_col_name or f"{prefix}_events_{suffix}",
                "WHE_MONGO_SUBSCRIPTIONS_COLLECTION": f"{prefix}_subscriptions_{suffix}",
                "WHE_MONGO_DELIVERIES_COLLECTION": f"{prefix}_deliveries_{suffix}",
            }
        )
    return env


def _write_env(env: dict[str, str], path: Path, force: bool) -> None:
    if path.exists() and not force:
        raise SystemExit(f"{path} already exists — pass --force to overwrite")
    body = "\n".join(f"{k}={v}" for k, v in env.items()) + "\n"
    path.write_text(body, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Generate a .env for webhook-engine")
    p.add_argument("--backend", choices=["pg", "mongo", "memory"], default="pg")
    p.add_argument("--source-key", default=None, help="auth secret; generated if omitted")
    p.add_argument("--prefix", default="wh", help="table/collection name prefix")
    p.add_argument("--suffix", default=None, help="unique suffix; timestamp-hex if omitted")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8080)
    # PG
    p.add_argument("--pg-dsn", default="postgresql+asyncpg://localhost:5432/webhooks")
    p.add_argument("--pg-table", dest="pg_events_table", default=None, help="events table override")
    # Mongo
    p.add_argument("--mongo-dsn", default="mongodb://localhost:27017")
    p.add_argument("--mongo-db", default="webhooks")
    p.add_argument("--mongo-col-name", default=None, help="events collection override")
    # output
    p.add_argument("--out", default=".env", help="output path")
    p.add_argument("--force", action="store_true", help="overwrite existing .env")
    args = p.parse_args(argv)

    env = _build_env(args)
    out = Path(args.out)
    _write_env(env, out, args.force)

    print(f"wrote {out} ({args.backend} profile)")
    print(f"  source key: {env['WHE_SOURCE_KEY']}")
    print("start the service with:  webhook-engine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
