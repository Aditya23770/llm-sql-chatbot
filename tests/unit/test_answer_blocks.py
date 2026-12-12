"""The answer block parser: typed tags in, validated blocks out, never an exception."""

from app.domain.contracts import AgentAnswer, ListBlock, NoteBlock, StatsBlock, TableBlock, TextBlock
from app.services.agent_protocol import answer_source, extract_analysis
from app.services.parsing.answer_blocks import MAX_BLOCKS, MAX_TABLE_ROWS, blocks_as_dicts, parse_blocks

TAGGED = """<text>Cardiology saw the most patients last month.</text>
<stats>
Patients: 412
**Share of visits:** 23%
</stats>
<list ordered>
1. Cardiology, 412
2. Orthopaedics, 365
</list>
<table>
| Department | Patients | Change |
|---|---|---|
| Cardiology | 412 |
</table>
<note>Cancelled visits are left out.</note>
<text>A second paragraph.</text>
<list>
- one
- two
</list>"""


def test_every_block_type_is_read_in_order():
    blocks = parse_blocks(TAGGED)
    assert [b.type for b in blocks] == ["text", "stats", "list", "table", "note", "text", "list"]
    assert blocks[1] == StatsBlock(items=[{"label": "Patients", "value": "412"},
                                          {"label": "Share of visits", "value": "23%"}])
    assert blocks[2] == ListBlock(ordered=True, items=["Cardiology, 412", "Orthopaedics, 365"])
    assert blocks[3] == TableBlock(columns=["Department", "Patients", "Change"], rows=[["Cardiology", "412", ""]])
    assert blocks[4] == NoteBlock(text="Cancelled visits are left out.")
    assert blocks[6] == ListBlock(ordered=False, items=["one", "two"])


def test_blocks_validate_through_the_answer_contract():
    answer = AgentAnswer.model_validate({"analysis": "x", "blocks": blocks_as_dicts(TAGGED)})
    assert len(answer.blocks) == 7 and isinstance(answer.blocks[0], TextBlock)


def test_mid_stream_text_is_safe():
    assert parse_blocks("<text>Half way through a sent") == [TextBlock(text="Half way through a sent")]
    assert parse_blocks("<text>Done.</text>\n<tab") == [TextBlock(text="Done.")]
    # an unclosed block ends where the next one opens
    assert [b.type for b in parse_blocks("<text>First\n<list>\n- a")] == ["text", "list"]
    table = parse_blocks("<table>\n| Name | Visits |\n|---")[0]
    assert table == TableBlock(columns=["Name", "Visits"], rows=[])


def test_untagged_text_is_read_as_markdown():
    blocks = parse_blocks("Plain answer.\n\n| a | b |\n|--|--|\n| 1 | 2 |\n\n- x\n- y\n\n> careful\n\n## Heading\nmore")
    assert [b.type for b in blocks] == ["text", "table", "list", "note", "text"]
    assert blocks[4].text == "**Heading**\nmore"


def test_malformed_blocks_fall_back_to_text_and_markup_is_stripped():
    assert parse_blocks("<table>| only one column |</table>") == [TextBlock(text="| only one column |")]
    assert parse_blocks("<stats></stats>") == []
    assert parse_blocks("<script>alert(1)</script> hi") == [TextBlock(text="alert(1) hi")]
    assert parse_blocks("") == []


def test_limits_hold():
    rows = "\n".join(f"| r{i} | {i} |" for i in range(200))
    table = parse_blocks(f"<table>\n| a | b |\n|---|---|\n{rows}\n</table>")[0]
    assert len(table.rows) == MAX_TABLE_ROWS
    many = "".join(f"<note>n{i}</note>" for i in range(100))
    assert len(parse_blocks(many)) == MAX_BLOCKS


def test_answer_source_keeps_block_tags_and_analysis_drops_them():
    full = TAGGED + "\n\nSELECT * FROM visits;\n<suggestions>\nq one\n</suggestions>"
    source = answer_source(full)
    assert "<stats>" in source and "SELECT" not in source and "suggestions" not in source
    plain = extract_analysis(full)
    assert "<" not in plain and plain.startswith("Cardiology saw the most patients")


def test_the_answer_prompt_names_every_block_tag():
    from pathlib import Path

    from app.services.agent_prompts import ANSWER_INSTRUCTION, agent_system_prompt  # noqa: F401

    system = (Path(__file__).resolve().parents[2] / "prompts" / "agent_system.txt").read_text()
    for tag in ("<text>", "<stats>", "<list>", "<list ordered>", "<table>", "<note>"):
        assert tag in system
    assert "<table>" in ANSWER_INSTRUCTION and "no SQL" in system
