from app.domain.contracts import Stat, StatsBlock, TableBlock, TextBlock
from app.services.presentation import header_label, present_blocks, present_table, present_value


def test_iso_and_postgres_spans_read_as_words():
    assert present_value("PT17H2M") == "17 hours 2 minutes"
    assert present_value("P1DT2H") == "1 day 2 hours"
    assert present_value("PT45S") == "45 seconds"
    assert present_value("3 days") == "3 days"
    assert present_value("1 day 02:03:04") == "1 day 2 hours"


def test_clock_times_and_plain_words_are_not_spans():
    assert present_value("09:30:00") == "9:30 AM IST"
    assert present_value("PT") == "PT"
    assert present_value("Paracetamol") == "Paracetamol"


def test_header_labels():
    assert header_label("waiting_time") == "Waiting time"
    assert header_label("patient_id") == "Patient ID"
    assert header_label("icu_beds") == "ICU beds"
    assert header_label("TSH level") == "TSH level"


def test_minutes_column_becomes_a_span_with_a_plain_heading():
    columns, rows = present_table(["test_name", "avg_wait_minutes"], [{"test_name": "TSH", "avg_wait_minutes": 1022.4}])
    assert columns == ["Test name", "Avg wait"]
    assert rows == [{"Test name": "TSH", "Avg wait": "17 hours 2 minutes"}]


def test_clock_hour_and_counts_are_left_as_numbers():
    columns, rows = present_table(
        ["admission_hour", "visit_count_per_day", "stay_days"],
        [{"admission_hour": 14, "visit_count_per_day": 3, "stay_days": 2}],
    )
    assert columns == ["Admission hour", "Visit count per day", "Stay"]
    assert rows[0] == {"Admission hour": 14, "Visit count per day": 3, "Stay": "2 days"}


def test_every_value_is_cleaned():
    columns, rows = present_table(
        ["status", "is_active", "scheduled_at", "waiting_time"],
        [{"status": "no_show", "is_active": True, "scheduled_at": "2026-12-11T14:00:00", "waiting_time": "PT2H5M"}],
    )
    assert columns == ["Status", "Is active", "Scheduled at", "Waiting time"]
    assert rows[0] == {"Status": "no show", "Is active": "Yes", "Scheduled at": "11 Dec 2026, 2:00 PM IST",
                       "Waiting time": "2 hours 5 minutes"}


def test_heading_clash_keeps_original():
    columns, _ = present_table(["avg_wait", "avg_wait_minutes"], [{"avg_wait": "x", "avg_wait_minutes": 5}])
    assert columns == ["Avg wait", "Avg wait minutes"]


def test_model_tables_and_stats_are_cleaned():
    blocks = present_blocks([
        TextBlock(text="hi"),
        TableBlock(columns=["Test", "Avg wait (minutes)"], rows=[["TSH", "1,022"]]),
        TableBlock(columns=["test_name", "waiting_time"], rows=[["TSH", "PT17H2M"]]),
        StatsBlock(items=[Stat(label="Slowest", value="PT17H2M")]),
    ])
    assert blocks[0].text == "hi"
    assert blocks[1].columns == ["Test", "Avg wait"] and blocks[1].rows == [["TSH", "17 hours 2 minutes"]]
    assert blocks[2].columns == ["Test name", "Waiting time"] and blocks[2].rows == [["TSH", "17 hours 2 minutes"]]
    assert blocks[3].items[0].value == "17 hours 2 minutes"


def test_grading_compares_minute_columns_in_shown_form():
    from app.services.evals.grading import normalize_rows, rows_match

    reference = normalize_rows([{"test_name": "TSH", "avg_wait_minutes": 1022.4}])
    shown = normalize_rows(present_table(["test_name", "avg_wait_minutes"],
                                         [{"test_name": "TSH", "avg_wait_minutes": 1022.4}])[1])
    assert rows_match(reference, shown)


def test_unit_in_the_middle_of_a_name():
    columns, rows = present_table(["test_name", "avg_hours_to_result"],
                                  [{"test_name": "TSH", "avg_hours_to_result": 16.9}])
    assert columns == ["Test name", "Avg time to result"]
    assert rows[0]["Avg time to result"] == "16 hours 54 minutes"


def test_singular_hour_or_day_without_span_words_stays_a_number():
    columns, rows = present_table(["hour_of_admission", "visit_day"], [{"hour_of_admission": 9, "visit_day": 3}])
    assert columns == ["Hour of admission", "Visit day"]
    assert rows[0] == {"Hour of admission": 9, "Visit day": 3}
