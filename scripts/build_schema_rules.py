"""Generate data/healthcare_schema_rules.json: the single source of truth for both the RAG index
and the deterministic SQL rule engine.

It merges three inputs:
  1. the LIVE database (information_schema): real data_type and nullability, so the config can never
     drift from the deployed tables;
  2. data/healthcare_schema_hints.json: human-written column descriptions and example values;
  3. a curated OVERLAY in this file: table descriptions, enum columns (allowed_values) and bounded
     numeric columns (min/max) that cannot be read from the schema alone.

The OUTPUT JSON is what the app reads at runtime. The engine and the indexer never import this script,
so regenerating the config is a build step, not a code dependency.

Usage:
    python -m scripts.build_schema_rules            # introspect the DB and write the JSON
    python -m scripts.build_schema_rules --dry-run  # print a summary, write nothing

DATABASE_URL (or DB_URL) comes from the environment or .env, never the command line.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.infrastructure.database.engine import create_engine  # noqa: E402

HINTS_PATH = ROOT / "data" / "healthcare_schema_hints.json"
OUTPUT_PATH = ROOT / "data" / "healthcare_schema_rules.json"
SCHEMA_NAME = "healthcare"

# How the rule engine groups Postgres types for literal type-checking.
TYPE_KINDS = {
    "integer": "numeric", "smallint": "numeric", "bigint": "numeric",
    "numeric": "numeric", "real": "numeric", "double precision": "numeric",
    "text": "text", "character varying": "text", "character": "text",
    "boolean": "boolean",
    "date": "date",
    "time without time zone": "time", "time with time zone": "time",
    "timestamp without time zone": "timestamp", "timestamp with time zone": "timestamp",
}

_COLUMNS_SQL = text(
    """
    SELECT c.table_name, c.column_name, c.data_type, c.is_nullable
    FROM information_schema.columns c
    JOIN information_schema.tables t
      ON t.table_schema = c.table_schema AND t.table_name = c.table_name
    WHERE c.table_schema = :schema AND t.table_type IN ('BASE TABLE', 'VIEW')
    ORDER BY c.table_name, c.ordinal_position
    """
)

# Curated, hand-tuned knowledge that the live schema cannot provide. Kept here (not in the app) so the
# output JSON stays the only runtime dependency.
TABLE_DESCRIPTIONS = {
    "departments": "The hospital's clinical units (e.g. Cardiology).",
    "doctors": "Practising and former doctors, with their department, specialty and fee.",
    "doctor_schedules": "Each doctor's recurring weekly clinic shifts.",
    "patients": "Registered patients and their demographics.",
    "insurance_providers": "Insurers the hospital works with.",
    "patient_insurance": "Patients' insurance policies and their coverage.",
    "appointments": "Outpatient consultations, both past and upcoming.",
    "diagnosis_codes": "ICD-10-style diagnosis reference list.",
    "appointment_diagnoses": "Diagnoses recorded at completed appointments.",
    "medications": "The hospital formulary of drugs.",
    "prescriptions": "Drugs prescribed at appointments.",
    "lab_tests": "Catalogue of lab tests with their normal ranges.",
    "lab_orders": "Lab tests ordered at appointments and their results.",
    "wards": "Inpatient wards.",
    "admissions": "Inpatient stays.",
    "vitals_log": "Recorded vital-sign readings for patients.",
    "invoices": "Patient bills, outpatient or inpatient.",
    "insurance_claims": "Claims submitted to insurers against invoices.",
    "payments": "Payments received against invoices.",
}

# allowed_values for enum-like text columns, keyed by "table.column".
ALLOWED_VALUES = {
    "doctors.gender": ["Male", "Female"],
    "patients.gender": ["Male", "Female", "Other"],
    "patients.blood_group": ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"],
    "insurance_providers.provider_type": ["private", "government"],
    "insurance_providers.network_tier": ["gold", "silver", "basic"],
    "appointments.visit_type": ["new", "follow_up", "emergency", "teleconsult"],
    "appointments.status": ["scheduled", "completed", "cancelled", "no_show"],
    "appointment_diagnoses.is_primary": [True, False],
    "lab_orders.status": ["pending", "completed"],
    "lab_orders.result_flag": ["low", "normal", "high"],
    "wards.ward_type": ["general", "private", "icu"],
    "admissions.discharge_status": ["recovered", "referred", "left_against_advice"],
    "medications.form": ["tablet", "capsule", "syrup", "injection", "inhaler", "ointment"],
    "invoices.status": ["paid", "partially_paid", "unpaid"],
    "insurance_claims.status": ["submitted", "approved", "partially_approved", "rejected"],
    "payments.method": ["upi", "card", "cash", "net_banking", "insurance"],
    "payments.payer": ["patient", "insurance"],
    "doctors.is_active": [True, False],
}

# Bounded numeric columns, keyed by "table.column": only columns with a genuine, documented range.
# Wide enough to admit clinical outliers (tachycardia, fever) while rejecting nonsense literals.
NUMERIC_RANGES = {
    "patient_insurance.coverage_percent": (0, 100),
    "doctor_schedules.weekday": (1, 7),
    "vitals_log.spo2_percent": (0, 100),
    "vitals_log.heart_rate": (0, 300),
    "vitals_log.systolic_bp": (0, 320),
    "vitals_log.diastolic_bp": (0, 220),
    "vitals_log.temperature_c": (25, 45),
    "vitals_log.weight_kg": (0, 700),
}

# Join paths out of each table, appended to the table description so both the RAG chunk and the model
# see how to join correctly (wrong joins are the most common text-to-SQL error). "a.b = c.d" form.
RELATIONSHIPS = {
    "doctors": ["doctors.department_id = departments.department_id"],
    "doctor_schedules": ["doctor_schedules.doctor_id = doctors.doctor_id"],
    "patient_insurance": [
        "patient_insurance.patient_id = patients.patient_id",
        "patient_insurance.provider_id = insurance_providers.provider_id",
    ],
    "appointments": [
        "appointments.patient_id = patients.patient_id",
        "appointments.doctor_id = doctors.doctor_id",
    ],
    "appointment_diagnoses": [
        "appointment_diagnoses.appointment_id = appointments.appointment_id",
        "appointment_diagnoses.code = diagnosis_codes.code",
    ],
    "prescriptions": [
        "prescriptions.appointment_id = appointments.appointment_id",
        "prescriptions.medication_id = medications.medication_id",
    ],
    "lab_orders": [
        "lab_orders.appointment_id = appointments.appointment_id",
        "lab_orders.test_id = lab_tests.test_id",
    ],
    "wards": ["wards.department_id = departments.department_id"],
    "admissions": [
        "admissions.patient_id = patients.patient_id",
        "admissions.ward_id = wards.ward_id",
        "admissions.attending_doctor_id = doctors.doctor_id",
    ],
    "vitals_log": [
        "vitals_log.patient_id = patients.patient_id",
        "vitals_log.appointment_id = appointments.appointment_id (nullable)",
        "vitals_log.admission_id = admissions.admission_id (nullable)",
    ],
    "invoices": [
        "invoices.patient_id = patients.patient_id",
        "invoices.appointment_id = appointments.appointment_id (nullable)",
        "invoices.admission_id = admissions.admission_id (nullable)",
    ],
    "insurance_claims": [
        "insurance_claims.invoice_id = invoices.invoice_id",
        "insurance_claims.policy_id = patient_insurance.policy_id",
    ],
    "payments": ["payments.invoice_id = invoices.invoice_id"],
}


def _describe_table(table_name: str) -> str:
    base = TABLE_DESCRIPTIONS.get(table_name, "")
    joins = RELATIONSHIPS.get(table_name)
    if joins:
        base = f"{base} Joins: {'; '.join(joins)}.".strip()
    return base


def load_hints() -> dict[str, dict]:
    entries = json.loads(HINTS_PATH.read_text(encoding="utf-8"))
    return {f"{e['table']}.{e['column']}": e for e in entries}


def build_rules(live: dict[str, list[dict]], hints: dict[str, dict]) -> dict:
    tables: dict[str, dict] = {}
    for table_name, columns in live.items():
        col_rules: dict[str, dict] = {}
        for col in columns:
            name = col["column"]
            key = f"{table_name}.{name}"
            hint = hints.get(key, {})
            data_type = col["data_type"]
            rule: dict = {
                "data_type": data_type,
                "kind": TYPE_KINDS.get(data_type, "other"),
                "nullable": col["nullable"],
                "description": hint.get("description", ""),
                "examples": [str(v) for v in hint.get("example_values", [])],
            }
            if key in ALLOWED_VALUES:
                rule["allowed_values"] = ALLOWED_VALUES[key]
            if key in NUMERIC_RANGES:
                lo, hi = NUMERIC_RANGES[key]
                rule["min"], rule["max"] = lo, hi
            col_rules[name] = rule
        tables[table_name] = {
            "description": _describe_table(table_name),
            "columns": col_rules,
        }
    return {"schema": SCHEMA_NAME, "tables": tables}


async def introspect(settings: Settings) -> dict[str, list[dict]]:
    engine = create_engine(settings.db_url)
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(_COLUMNS_SQL, {"schema": SCHEMA_NAME})).all()
    finally:
        await engine.dispose()
    live: dict[str, list[dict]] = {}
    for table_name, column_name, data_type, is_nullable in rows:
        live.setdefault(table_name, []).append(
            {"column": column_name, "data_type": data_type, "nullable": is_nullable == "YES"}
        )
    return live


async def run(dry_run: bool) -> None:
    settings = Settings()
    if not settings.db_url:
        sys.exit("DATABASE_URL (or DB_URL) is not set. Put it in .env or the environment.")
    live = await introspect(settings)
    hints = load_hints()
    rules = build_rules(live, hints)

    n_tables = len(rules["tables"])
    n_columns = sum(len(t["columns"]) for t in rules["tables"].values())
    n_enums = sum(1 for t in rules["tables"].values() for c in t["columns"].values() if "allowed_values" in c)
    n_ranges = sum(1 for t in rules["tables"].values() for c in t["columns"].values() if "min" in c)
    missing = [f"{tn}.{cn}" for tn, t in rules["tables"].items()
               for cn, c in t["columns"].items() if not c["description"]]

    print(f"{n_tables} tables, {n_columns} columns, {n_enums} enum columns, {n_ranges} bounded numerics.")
    if missing:
        print(f"WARNING: {len(missing)} columns have no description: {', '.join(missing)}")
    if dry_run:
        print("--dry-run: nothing written.")
        return
    OUTPUT_PATH.write_text(json.dumps(rules, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH.relative_to(ROOT)}.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print a summary, write nothing")
    args = parser.parse_args()
    asyncio.run(run(args.dry_run))


if __name__ == "__main__":
    main()
