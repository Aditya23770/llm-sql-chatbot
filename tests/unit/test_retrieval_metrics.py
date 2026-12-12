from app.services.evals.retrieval import average, expected_tables, retrieval_metrics, table_from_heading


def test_expected_tables_skips_cte_names():
    sql = ("WITH busy AS (SELECT doctor_id FROM appointments) "
           "SELECT d.full_name FROM doctors d JOIN busy b ON b.doctor_id = d.doctor_id")
    assert expected_tables(sql) == ["appointments", "doctors"]


def test_table_from_heading():
    assert table_from_heading("Table Patients") == "patients"


def test_metrics_at_k():
    m = retrieval_metrics(["appointments", "doctors"], ["patients", "doctors", "billing", "appointments", "x"])
    assert m["recall@1"] == 0.0 and m["hit@1"] == 0.0
    assert m["recall@3"] == 0.5 and m["precision@3"] == 0.333 and m["hit@3"] == 1.0
    assert m["recall@5"] == 1.0 and m["precision@5"] == 0.4
    assert m["mrr"] == 0.5


def test_nothing_retrieved_scores_zero():
    m = retrieval_metrics(["patients"], [])
    assert m["recall@5"] == 0.0 and m["mrr"] == 0.0


def test_average():
    assert average([{"a": 1.0}, {"a": 0.0}]) == {"a": 0.5}


def test_report_lists_each_k_and_each_question():
    from benchmarks.run_retrieval_eval import summarize

    sample = {"id": "h01", "expected": ["patients"], "retrieved": ["patients", "doctors"], "search_ms": 120,
              "metrics": retrieval_metrics(["patients"], ["patients", "doctors"])}
    report = summarize([sample])
    assert "| 1 | 1.00 | 1.00 | 1.00 | 1.00 |" in report and "| 5 | 1.00 | 0.20 | 0.33 | 1.00 |" in report
    assert "| h01 | patients | patients, doctors | 1.00 |" in report


def test_f1_combines_recall_and_precision():
    m = retrieval_metrics(["a", "b"], ["a", "x", "b", "y"])
    assert m["f1@1"] == 0.667  # p=1, r=0.5
    assert m["f1@4"] == 0.667  # p=0.5, r=1
    assert retrieval_metrics(["a"], ["x"])["f1@1"] == 0.0


def test_report_shows_scores_and_a_threshold_hint():
    from benchmarks.run_retrieval_eval import summarize

    sample = {"id": "h02", "expected": ["doctors"], "retrieved": ["doctors", "patients"], "scores": [0.71, 0.48],
              "search_ms": 100, "metrics": retrieval_metrics(["doctors"], ["doctors", "patients"])}
    report = summarize([sample])
    assert "doctors (0.71), patients (0.48)" in report
    assert "at or below 0.71 keeps every needed table" in report


def test_threshold_sweep_counts_recall_and_tables_kept():
    from benchmarks.run_retrieval_eval import threshold_sweep

    sample = {"id": "h05", "expected": ["appointments", "doctors"],
              "retrieved": ["appointments", "doctors", "patients", "invoices"], "scores": [0.80, 0.66, 0.61, 0.52]}
    rows = "\n".join(threshold_sweep([sample], (0.60, 0.70)))
    assert "| off | 1.00 | 0.50 | 4.0 | 0 of 1 |" in rows
    assert "| 0.60 | 1.00 | 0.67 | 3.0 | 0 of 1 |" in rows
    assert "| 0.70 | 0.50 | 1.00 | 1.0 | 1 of 1 |" in rows
