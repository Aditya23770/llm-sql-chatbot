"""The healthcare seed data is deterministic and internally consistent (no database needed)."""

import datetime as dt
import json
from collections import Counter
from decimal import Decimal

import pytest

from app.core.config import PROJECT_ROOT, Settings
from app.infrastructure.database.query_executor import PostgresQueryExecutor
from scripts.seed_healthcare import LOAD_ORDER, asyncpg_dsn, generate

TODAY = dt.date(2026, 12, 12)


@pytest.fixture(scope="module")
def dataset():
    return generate(seed=42, n_patients=300, n_doctors=30, today=TODAY)


def rows(ds, table):
    columns, data = ds.tables[table]
    return [dict(zip(columns, row, strict=True)) for row in data]


def test_same_seed_gives_same_data(dataset):
    again = generate(seed=42, n_patients=300, n_doctors=30, today=TODAY)
    assert again.tables == dataset.tables


def test_every_table_is_generated_and_hinted(dataset):
    assert set(dataset.tables) == set(LOAD_ORDER)
    hints = json.loads((PROJECT_ROOT / "data" / "healthcare_schema_hints.json").read_text())
    hinted = {(h["table"], h["column"]) for h in hints}
    generated = {(t, c) for t, (cols, _) in dataset.tables.items() for c in cols}
    assert generated == hinted


def test_appointments_respect_registration_and_today(dataset):
    registered = {p["patient_id"]: p["registered_on"] for p in rows(dataset, "patients")}
    for a in rows(dataset, "appointments"):
        assert a["scheduled_at"].date() >= registered[a["patient_id"]]
        if a["scheduled_at"].date() > TODAY:
            assert a["status"] in ("scheduled", "cancelled")


def test_invoice_status_matches_payments(dataset):
    paid = Counter()
    for p in rows(dataset, "payments"):
        paid[p["invoice_id"]] += Decimal(p["amount"])
    for inv in rows(dataset, "invoices"):
        total, got = Decimal(inv["total_amount"]), paid[inv["invoice_id"]]
        assert got <= total
        expected = "paid" if got == total else "unpaid" if got == 0 else "partially_paid"
        assert inv["status"] == expected


def test_claims_never_exceed_invoices(dataset):
    totals = {i["invoice_id"]: Decimal(i["total_amount"]) for i in rows(dataset, "invoices")}
    for c in rows(dataset, "insurance_claims"):
        assert Decimal(c["claimed_amount"]) <= totals[c["invoice_id"]]
        if c["approved_amount"] is not None:
            assert Decimal(c["approved_amount"]) <= Decimal(c["claimed_amount"])


def test_asyncpg_dsn_drops_channel_binding():
    url = "postgresql://u:p@host/db?sslmode=require&channel_binding=require"
    assert asyncpg_dsn(url) == "postgresql://u:p@host/db?sslmode=require"


def test_executor_rejects_unsafe_schema_names():
    with pytest.raises(ValueError):
        PostgresQueryExecutor(engine=None, statement_timeout_ms=1000, schema='x"; DROP SCHEMA public; --')


def test_relative_paths_resolve_from_project_root(monkeypatch):
    monkeypatch.setenv("SCHEMA_HINTS_PATH", "data/healthcare_schema_hints.json")
    assert Settings(_env_file=None).schema_hints_path == PROJECT_ROOT / "data" / "healthcare_schema_hints.json"
