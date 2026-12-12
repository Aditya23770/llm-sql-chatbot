"""Unit tests for the ReAct text protocol parser (no framework, just our own parsing)."""

from app.services.agent_protocol import Action, extract_analysis, extract_suggestions, parse_action


def test_parses_display_sql_with_status():
    text = '<status>Counting visits</status>\n<sql purpose="display">SELECT 1;</sql>'
    action = parse_action(text)
    assert action == Action(kind="sql", status="Counting visits", sql="SELECT 1;", purpose="display")


def test_parses_analysis_purpose():
    action = parse_action('<sql purpose="analysis">SELECT count(*) FROM appointments;</sql>')
    assert action.kind == "sql" and action.purpose == "analysis"


def test_sql_without_purpose_defaults_to_display():
    action = parse_action("<sql>SELECT 1;</sql>")
    assert action.kind == "sql" and action.purpose == "display"


def test_parses_fetch():
    action = parse_action("<status>Need more</status><fetch>admissions</fetch>")
    assert action.kind == "fetch" and action.fetch == "admissions"


def test_parses_ready():
    assert parse_action("<status>Done</status><ready/>").kind == "ready"
    assert parse_action("<ready>").kind == "ready"


def test_sql_takes_precedence_over_ready():
    action = parse_action("<sql>SELECT 1;</sql><ready/>")
    assert action.kind == "sql"


def test_bare_select_is_treated_as_display_sql():
    action = parse_action("Sure, here it is:\nSELECT * FROM patients;")
    assert action.kind == "sql" and action.sql.startswith("SELECT") and action.purpose == "display"


def test_empty_or_chatter_is_ready():
    assert parse_action("I think we're all set here.").kind == "ready"


def test_status_is_truncated_and_detagged():
    long = "x" * 300
    action = parse_action(f"<status>{long}</status><ready/>")
    assert len(action.status) == 120


def test_extract_analysis_strips_suggestions_and_tags():
    text = "Here is the analysis.\n<suggestions>\nfoo\nbar\n</suggestions>"
    assert extract_analysis(text) == "Here is the analysis."


def test_extract_suggestions_limits_to_three():
    text = "<suggestions>\n- one\n- two\n3. three\n4. four\n</suggestions>"
    assert extract_suggestions(text) == ["one", "two", "three"]


def test_no_suggestions_block_returns_empty():
    assert extract_suggestions("just an analysis, no block") == []


def test_suggestions_tag_with_spaces_is_still_split_out():
    from app.services.agent_protocol import extract_analysis, extract_suggestions

    text = "Cardiology has 13 doctors.\n\n< suggestions>\nOne\nTwo\nThree"
    assert extract_analysis(text) == "Cardiology has 13 doctors."
    assert extract_suggestions(text) == ["One", "Two", "Three"]


def test_a_tag_cut_off_mid_stream_is_hidden():
    from app.services.agent_protocol import extract_analysis

    assert extract_analysis("Cardiology has 13 doctors.\n\n<sugg") == "Cardiology has 13 doctors."


def test_a_query_pasted_into_the_answer_is_removed_but_prose_is_kept():
    from app.services.agent_protocol import extract_analysis

    text = ("General Medicine leads with 892 visits.\n\nWith 14 departments from top to bottom, the spread is wide."
            "\n\n\nSELECT d.name,\n       COUNT(*)\nFROM departments d\nGROUP BY d.name;")
    assert extract_analysis(text) == ("General Medicine leads with 892 visits.\n\n"
                                      "With 14 departments from top to bottom, the spread is wide.")
