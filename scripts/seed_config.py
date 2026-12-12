"""Push, show or diff the runtime config (prompt, few-shots, generation and rate limits) stored in Redis.

The app reads `sqlchat:config:runtime` from Redis on every request (cached in-process for
RUNTIME_CONFIG_TTL_SECONDS), so a `push` changes the prompt live without a redeploy.
A non-public DB_SCHEMA uses its own key, `sqlchat:config:runtime:<DB_SCHEMA>`.

Usage (REDIS_URL comes from the environment or .env, never from the command line):
    python -m scripts.seed_config push   [--file config/runtime_config.json]
    python -m scripts.seed_config show
    python -m scripts.seed_config diff   [--file config/runtime_config.json]
"""

import argparse
import asyncio
import difflib
import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.infrastructure.config.repositories import parse_runtime_config, runtime_config_key
from app.infrastructure.redis_client import create_redis_client


def _pretty(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True)


async def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["push", "show", "diff"])
    parser.add_argument("--file", type=Path, default=settings.runtime_config_path)
    args = parser.parse_args(argv)

    key = runtime_config_key(settings.db_schema)
    redis = create_redis_client(settings.redis_url)
    if redis is None:
        print("REDIS_URL is not set; nothing to do.", file=sys.stderr)
        return 1
    try:
        if args.command == "push":
            document = json.loads(args.file.read_text(encoding="utf-8"))
            parse_runtime_config(document)  # refuse to push a document the app could not read
            await redis.set(key, json.dumps(document, ensure_ascii=False))
            print(f"Pushed prompt version {document['prompt']['version']} to {key}.")
        elif args.command == "show":
            raw = await redis.get(key)
            print(_pretty(json.loads(raw)) if raw else "(not set: the app uses the bundled file)")
        else:
            raw = await redis.get(key)
            live = _pretty(json.loads(raw)).splitlines() if raw else []
            local = _pretty(json.loads(args.file.read_text(encoding="utf-8"))).splitlines()
            diff = list(difflib.unified_diff(live, local, "redis", str(args.file), lineterm=""))
            print("\n".join(diff) if diff else "No differences.")
    finally:
        await redis.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
