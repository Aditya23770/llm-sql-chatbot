"""Optional one-time demo setup: runs db/seed.sql only when the demo tables don't exist yet.

Lets a fresh Neon database come up with demo data without anyone copying its password around.
Turn on with SEED_DEMO_DATA=true, then turn it off again.
"""

import logging
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)


class DemoSeeder:
    def __init__(self, engine: AsyncEngine, seed_file: Path, marker_table: str = "customers") -> None:
        self._engine = engine
        self._seed_file = seed_file
        self._marker_table = marker_table

    async def seed_if_empty(self) -> bool:
        async with self._engine.begin() as conn:
            exists = (await conn.execute(text("SELECT to_regclass(:t)"), {"t": self._marker_table})).scalar()
            if exists:
                return False
            for statement in _statements(self._seed_file.read_text(encoding="utf-8")):
                await conn.execute(text(statement))
        logger.info("demo data created from %s", self._seed_file.name)
        return True


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
