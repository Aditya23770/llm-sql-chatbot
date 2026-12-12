"""Unit tests for the deterministic SQL rule engine."""

import pytest

from app.domain.contracts import SchemaRules
from app.services.sql_rule_engine import SqlRuleEngine

RULES = {
    "schema": "healthcare",
    "tables": {
        "appointments": {
            "description": "Outpatient consultations.",
            "columns": {
                "appointment_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "patient_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "doctor_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "scheduled_at": {"data_type": "timestamp without time zone", "kind": "timestamp",
                                 "nullable": False},
                "status": {"data_type": "text", "kind": "text", "nullable": False,
                           "allowed_values": ["scheduled", "completed", "cancelled", "no_show"]},
            },
        },
        "patient_insurance": {
            "description": "Policies.",
            "columns": {
                "policy_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "patient_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "coverage_percent": {"data_type": "smallint", "kind": "numeric", "nullable": False,
                                     "min": 0, "max": 100},
            },
        },
        "patients": {
            "description": "Patients.",
            "columns": {
                "patient_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "full_name": {"data_type": "text", "kind": "text", "nullable": False},
                "is_vip": {"data_type": "boolean", "kind": "boolean", "nullable": True},
            },
        },
    },
}


@pytest.fixture
def engine() -> SqlRuleEngine:
    return SqlRuleEngine(SchemaRules.model_validate(RULES))


def test_valid_simple_query_passes(engine: SqlRuleEngine) -> None:
    assert engine.check("SELECT patient_id FROM appointments WHERE status = 'completed'").ok


def test_unknown_table_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM patient WHERE patient_id = 1")
    assert not result.ok
    assert any(v.code == "unknown_table" for v in result.violations)


def test_unknown_qualified_column_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT a.nonexistent FROM appointments a")
    assert not result.ok
    assert any(v.code == "unknown_column" for v in result.violations)


def test_unknown_unqualified_column_single_table_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT made_up_col FROM appointments")
    assert not result.ok
    assert any(v.code == "unknown_column" for v in result.violations)


def test_type_mismatch_numeric_column_vs_text(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM appointments WHERE appointment_id = 'tuesday'")
    assert not result.ok
    assert any(v.code == "type_mismatch" for v in result.violations)


def test_text_column_vs_number_is_type_mismatch(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM patients WHERE full_name = 42")
    assert not result.ok
    assert any(v.code == "type_mismatch" for v in result.violations)


def test_bad_enum_value_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM appointments WHERE status = 'done'")
    assert not result.ok
    assert any(v.code == "not_allowed_value" for v in result.violations)


def test_good_enum_value_passes(engine: SqlRuleEngine) -> None:
    assert engine.check("SELECT * FROM appointments WHERE status IN ('completed', 'cancelled')").ok


def test_enum_in_list_with_bad_value_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM appointments WHERE status IN ('completed', 'nope')")
    assert not result.ok
    assert any(v.code == "not_allowed_value" for v in result.violations)


def test_out_of_range_equality_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM patient_insurance WHERE coverage_percent = 150")
    assert not result.ok
    assert any(v.code == "out_of_range" for v in result.violations)


def test_in_range_value_passes(engine: SqlRuleEngine) -> None:
    assert engine.check("SELECT * FROM patient_insurance WHERE coverage_percent = 80").ok


def test_between_out_of_range_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM patient_insurance WHERE coverage_percent BETWEEN 0 AND 200")
    assert not result.ok
    assert any(v.code == "out_of_range" for v in result.violations)


def test_boolean_column_vs_string_is_type_mismatch(engine: SqlRuleEngine) -> None:
    # 'yes'/'true' cast fine; a non-boolean word does not.
    result = engine.check("SELECT * FROM patients WHERE is_vip = 'maybe'")
    assert not result.ok
    assert any(v.code == "type_mismatch" for v in result.violations)


# --- The important false-positive guards: derived names must NOT be flagged. ---


def test_cte_derived_column_not_flagged(engine: SqlRuleEngine) -> None:
    sql = (
        "WITH per_doctor AS ("
        "  SELECT doctor_id, COUNT(*) AS visit_count FROM appointments GROUP BY doctor_id"
        ") SELECT doctor_id, visit_count FROM per_doctor WHERE visit_count > 10"
    )
    assert engine.check(sql).ok


def test_window_function_alias_not_flagged(engine: SqlRuleEngine) -> None:
    sql = (
        "SELECT doctor_id, ROW_NUMBER() OVER (PARTITION BY doctor_id ORDER BY scheduled_at) AS rn "
        "FROM appointments"
    )
    assert engine.check(sql).ok


def test_select_alias_in_order_by_not_flagged(engine: SqlRuleEngine) -> None:
    sql = "SELECT patient_id AS pid, COUNT(*) AS n FROM appointments GROUP BY patient_id ORDER BY n DESC"
    assert engine.check(sql).ok


def test_join_with_qualified_columns_passes(engine: SqlRuleEngine) -> None:
    sql = (
        "SELECT p.full_name, a.status FROM appointments a "
        "JOIN patients p ON p.patient_id = a.patient_id WHERE a.status = 'completed'"
    )
    assert engine.check(sql).ok


def test_real_unqualified_column_in_join_passes(engine: SqlRuleEngine) -> None:
    # full_name exists in patients, so an unqualified reference across the join is valid.
    sql = "SELECT full_name FROM appointments a JOIN patients p ON p.patient_id = a.patient_id"
    assert engine.check(sql).ok


def test_hallucinated_unqualified_column_in_join_is_flagged(engine: SqlRuleEngine) -> None:
    # Strict: an unqualified column in NONE of the joined tables is a real error.
    sql = "SELECT made_up FROM appointments a JOIN patients p ON p.patient_id = a.patient_id"
    result = engine.check(sql)
    assert not result.ok
    assert any(v.code == "unknown_column" for v in result.violations)


def test_subquery_derived_alias_not_flagged(engine: SqlRuleEngine) -> None:
    sql = "SELECT t.cnt FROM (SELECT COUNT(*) AS cnt FROM appointments) t WHERE t.cnt > 5"
    assert engine.check(sql).ok


def test_malformed_sql_passes_without_raising(engine: SqlRuleEngine) -> None:
    # The engine must never raise; SQLGuard is responsible for rejecting non-queries.
    assert engine.check("not even sql ((").ok


# --- Edge cases: valid SQL Postgres accepts must NOT be flagged. ---


def test_mixed_case_table_name_resolves(engine: SqlRuleEngine) -> None:
    # Unquoted identifiers fold to lower case in Postgres, so this is table `appointments`.
    assert engine.check("SELECT patient_id FROM Appointments").ok


def test_numeric_column_against_numeric_string_passes(engine: SqlRuleEngine) -> None:
    # integer = '5' casts fine in Postgres; only a non-numeric string is a mistake.
    assert engine.check("SELECT * FROM appointments WHERE appointment_id = '5'").ok


def test_boolean_column_against_boolish_string_passes(engine: SqlRuleEngine) -> None:
    assert engine.check("SELECT * FROM patients WHERE is_vip = 'true'").ok
    assert engine.check("SELECT * FROM patients WHERE is_vip = TRUE").ok


def test_null_comparison_is_not_flagged(engine: SqlRuleEngine) -> None:
    assert engine.check("SELECT * FROM appointments WHERE status = NULL").ok
    assert engine.check("SELECT * FROM appointments WHERE status IS NULL").ok


def test_negative_number_out_of_range_is_flagged(engine: SqlRuleEngine) -> None:
    result = engine.check("SELECT * FROM patient_insurance WHERE coverage_percent = -5")
    assert not result.ok
    assert any(v.code == "out_of_range" for v in result.violations)


def test_function_on_column_is_not_flagged(engine: SqlRuleEngine) -> None:
    # The literal is compared to a function result, not the raw column -> not type-checked.
    assert engine.check(
        "SELECT * FROM appointments WHERE date_part('year', scheduled_at) = 2024"
    ).ok


def test_not_equal_enum_is_not_flagged(engine: SqlRuleEngine) -> None:
    # `status != 'done'` is a valid (if empty) filter; only equality/IN are enum-checked.
    assert engine.check("SELECT * FROM appointments WHERE status != 'done'").ok


def test_wrong_case_enum_value_is_flagged(engine: SqlRuleEngine) -> None:
    # Values are case-sensitive like the data: 'Completed' would match no rows.
    result = engine.check("SELECT * FROM appointments WHERE status = 'Completed'")
    assert not result.ok
    assert any(v.code == "not_allowed_value" for v in result.violations)


def test_column_to_column_comparison_is_not_flagged(engine: SqlRuleEngine) -> None:
    assert engine.check(
        "SELECT * FROM appointments a JOIN patients p ON a.patient_id = p.patient_id"
    ).ok
