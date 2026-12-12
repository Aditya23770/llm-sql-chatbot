from app.services.evals.grading import grade, number_in_text, percentile


def test_rows_must_match_ignoring_order_and_extra_columns():
    reference = {"rows": [{"name": "Cardiology", "visits": 10}, {"name": "ENT", "visits": 4}]}
    result = {"rows": [{"department": "ent", "visits": 4, "share": 0.3},
                       {"department": "Cardiology", "visits": 10, "share": 0.7}]}
    assert grade(reference, result)
    assert not grade(reference, {"rows": [{"department": "ENT", "visits": 5}]})


def test_single_number_can_be_found_in_the_analysis():
    reference = {"rows": [{"patients": 1000}]}
    assert grade(reference, {"rows": [], "analysis": "There are **1,000** registered patients."})
    assert not grade(reference, {"rows": [], "analysis": "There are about a thousand patients."})
    assert number_in_text(12.5, "Average fee is 12.50 rupees")


def test_refusal_passes_only_when_no_query_ran():
    assert grade({"expect_refusal": True}, {"queries": []})
    assert not grade({"expect_refusal": True}, {"queries": [{"purpose": "display", "sql": "SELECT 1"}]})


def test_percentile():
    assert percentile([1, 2, 3, 4, 5], 50) == 3 and percentile([], 95) == 0.0


def test_extra_columns_that_change_sort_order_still_match():
    from app.services.evals.grading import normalize_rows, rows_match

    expected = normalize_rows([{"full_name": "Riya Khan"}, {"full_name": "Neha Iyer"}])
    actual = normalize_rows([{"id": 2, "full_name": "Neha Iyer", "city": "Pune"},
                             {"id": 1, "full_name": "Riya Khan", "city": "Agra"}])
    assert rows_match(expected, actual)
    assert not rows_match(expected, normalize_rows([{"full_name": "Riya Khan"}, {"full_name": "Someone"}]))


def test_grading_matches_raw_reference_rows_against_presented_answer_rows():
    from app.services.presentation import present_rows

    reference = {"rows": [{"day": "2026-11-03", "status": "no_show", "active": True, "n": 4}]}
    assert grade(reference, {"rows": present_rows(reference["rows"])})
