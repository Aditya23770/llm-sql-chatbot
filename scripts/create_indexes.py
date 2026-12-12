"""Create the handful of secondary indexes worth having on the healthcare schema.

The dataset is small (largest table ~10k rows), so the schema already ships with indexes on the hot
join/filter paths and NO partitioning is needed (partitioning only pays off at millions of rows per
table). This script adds the three remaining indexes that the common analytics questions actually hit:
GROUP BY / join columns on the larger child tables. Every statement is `IF NOT EXISTS`, so running it
repeatedly is safe and it will never touch an index that already exists.

Usage:
    python -m scripts.create_indexes            # create any missing indexes
    python -m scripts.create_indexes --dry-run  # print what would run, change nothing

DATABASE_URL (or DB_URL) comes from the environment or .env, never the command line.
"""

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.infrastructure.database.engine import create_engine  # noqa: E402

SCHEMA = "healthcare"

# (index name, table, column) — columns the example questions group/join on, on the larger tables.
INDEXES = [
    ("appointment_diagnoses_code_idx", "appointment_diagnoses", "code"),      # "most common diagnoses"
    ("prescriptions_medication_id_idx", "prescriptions", "medication_id"),    # "most prescribed drug"
    ("invoices_appointment_id_idx", "invoices", "appointment_id"),            # appointment -> invoice joins
]


async def run(dry_run: bool) -> None:
    settings = Settings()
    if not settings.db_url:
        sys.exit("DATABASE_URL (or DB_URL) is not set. Put it in .env or the environment.")
    statements = [
        (name, f'CREATE INDEX IF NOT EXISTS {name} ON {SCHEMA}.{table} ("{column}");')
        for name, table, column in INDEXES
    ]
    if dry_run:
        for _, stmt in statements:
            print(stmt)
        print("--dry-run: nothing executed.")
        return
    engine = create_engine(settings.db_url)
    try:
        async with engine.begin() as conn:
            for name, stmt in statements:
                await conn.execute(text(stmt))
                print(f"ensured {name}")
    finally:
        await engine.dispose()
    print("Done.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print the statements, change nothing")
    args = parser.parse_args()
    asyncio.run(run(args.dry_run))


if __name__ == "__main__":
    main()
