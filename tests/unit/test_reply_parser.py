from app.services.parsing.reply_parser import MAX_REPLY_CHARS, extract_reply, extract_suggestions


def test_reply_is_extracted_without_thinking_or_tags():
    raw = "<thinking>user wants help</thinking>\n<reply>\nI can answer <b>data</b> questions.\n</reply>"
    assert extract_reply(raw) == "I can answer data questions."


def test_sql_block_always_wins_over_a_reply():
    assert extract_reply("<reply>hi</reply><sql>SELECT 1;</sql>") is None
    assert extract_reply("SELECT 1;") is None


def test_unterminated_or_empty_reply():
    assert extract_reply("<reply>Ask me about patients") == "Ask me about patients"
    assert extract_reply("<reply>   </reply>") is None


def test_reply_is_capped():
    assert len(extract_reply("<reply>" + "x" * 5000 + "</reply>")) == MAX_REPLY_CHARS


def test_suggestions_are_not_part_of_the_reply():
    raw = "<reply>Pick a lens.</reply>\n<suggestions>\n- Revenue per month\n</suggestions>"
    assert extract_reply(raw) == "Pick a lens."


def test_suggestions_strip_bullets_dedupe_and_keep_three():
    raw = "<suggestions>\n- One?\n2. Two?\n* One?\n\n• Three?\nFour?\n</suggestions>"
    assert extract_suggestions(raw) == ["One?", "Two?", "Three?"]


def test_no_suggestions_block():
    assert extract_suggestions("<sql>SELECT 1;</sql>") == []
