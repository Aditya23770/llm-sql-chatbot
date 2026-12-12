"""Split the streamed answer into typed blocks the page lays out one by one.

The answer model wraps each piece of its answer in a tag that names its type:

    <text>Cardiology saw the most patients last month.</text>
    <stats>
    Patients: 412
    Share of all visits: 23%
    </stats>
    <list ordered>
    - Cardiology, 412
    - Orthopaedics, 365
    </list>
    <table>
    | Department | Patients |
    |---|---|
    | Cardiology | 412 |
    </table>
    <note>Cancelled visits are left out.</note>

Any number of each type, in any order. Tags stream well: the page can draw every block while the model is
still writing it, which a JSON answer can't do until it is complete. Parsing is lenient, because
open-weight models are not perfectly obedient: an unclosed tag runs to the end of the text, text outside
any tag becomes text, lists or tables (read from its markdown), and a half-written opening tag at the end
of a stream is dropped. Every block is validated by its pydantic model, and anything that fails falls
back to plain text, so a malformed answer still shows.
"""

from __future__ import annotations

import re

from pydantic import ValidationError

from app.domain.contracts import (
    AnswerBlock,
    ListBlock,
    NoteBlock,
    Stat,
    StatsBlock,
    TableBlock,
    TextBlock,
)

BLOCK_TYPES = ("text", "list", "table", "stats", "note")
MAX_BLOCKS = 30
MAX_TEXT_CHARS = 4000
MAX_LIST_ITEMS = 30
MAX_TABLE_ROWS = 50
MAX_TABLE_COLUMNS = 10
MAX_CELL_CHARS = 300
MAX_STATS = 6

_BLOCK = re.compile(
    r"<\s*(text|list|table|stats|note)((?:\s+[a-z_]+(?:\s*=\s*[\"']?[a-z_]+[\"']?)?)*)\s*>(.*?)"
    r"(?:<\s*/\s*\1\s*>|(?=<\s*(?:text|list|table|stats|note)\b[^>]*>)|$)",
    re.DOTALL | re.IGNORECASE,
)
_ANY_TAG = re.compile(r"<\s*/?\s*[a-z_]+(?:\s[^>]*)?>", re.IGNORECASE)
_PARTIAL_TAG = re.compile(r"<\s*/?\s*[a-z_]*(?:\s[^>]*)?$", re.IGNORECASE)  # cut off mid-stream
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)")
_HEADING = re.compile(r"^\s*#{1,6}\s+(.*)")
_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")
_FENCE = re.compile(r"^\s*```")


def parse_blocks(text: str) -> list[AnswerBlock]:
    """The answer as typed blocks, in order. Never raises: anything unreadable becomes text."""
    text = _PARTIAL_TAG.sub("", text or "")
    blocks: list[AnswerBlock] = []
    cursor = 0
    for match in _BLOCK.finditer(text):
        blocks.extend(_infer(text[cursor:match.start()]))
        kind, attrs, body = match.group(1).lower(), match.group(2).lower(), match.group(3)
        blocks.extend(_typed(kind, attrs, body))
        cursor = match.end()
    blocks.extend(_infer(text[cursor:]))
    return blocks[:MAX_BLOCKS]


def blocks_as_dicts(text: str) -> list[dict]:
    return [block.model_dump() for block in parse_blocks(text)]


# ---- tagged blocks --------------------------------------------------------------------------------


def _typed(kind: str, attrs: str, body: str) -> list[AnswerBlock]:
    body = _ANY_TAG.sub("", body).strip("\n")
    if not body.strip():
        return []
    try:
        if kind == "list":
            return [_list(body.splitlines(), ordered="ordered" in attrs)]
        if kind == "table":
            table = _table(body.splitlines())
            return [table] if table else _infer(body)
        if kind == "stats":
            return [_stats(body.splitlines())]
        if kind == "note":
            return [NoteBlock(text=_clip(" ".join(body.split()), MAX_TEXT_CHARS))]
        return _infer(body)  # <text> may still hold a stray list; read it the same way as untagged text
    except ValidationError:
        return [TextBlock(text=_clip(body.strip(), MAX_TEXT_CHARS))]


def _list(lines: list[str], ordered: bool) -> ListBlock:
    items = []
    for line in lines:
        match = _BULLET.match(line) or _NUMBERED.match(line)
        item = (match.group(1) if match else line).strip()
        if item:
            items.append(_clip(item, MAX_CELL_CHARS))
    return ListBlock(ordered=ordered, items=items[:MAX_LIST_ITEMS])


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [_clip(cell.strip(), MAX_CELL_CHARS) for cell in line.split("|")]


def _table(lines: list[str]) -> TableBlock | None:
    rows = [_cells(line) for line in lines if "|" in line]
    rows = [row for row in rows if not all(_SEPARATOR_CELL.match(cell) for cell in row if cell)]
    if not rows or len(rows[0]) < 2:
        return None
    columns = rows[0][:MAX_TABLE_COLUMNS]
    return TableBlock(columns=columns, rows=[row[:MAX_TABLE_COLUMNS] for row in rows[1:MAX_TABLE_ROWS + 1]])


def _stats(lines: list[str]) -> StatsBlock:
    items = []
    for line in lines:
        line = (_BULLET.match(line) or _NUMBERED.match(line) or re.match(r"(.*)", line)).group(1).strip()
        line = line.replace("**", "")
        if not line:
            continue
        label, sep, value = line.partition(":")
        if not sep or not value.strip():
            label, value = "", line
        items.append(Stat(label=_clip(label.strip(), 80), value=_clip(value.strip(), 80)))
    return StatsBlock(items=items[:MAX_STATS])


# ---- untagged text: read its markdown -------------------------------------------------------------


def _infer(text: str) -> list[AnswerBlock]:
    """Untagged text, read as markdown: paragraphs, bullet or numbered lists, pipe tables, > notes."""
    text = _ANY_TAG.sub("", text)
    blocks: list[AnswerBlock] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or _FENCE.match(line):
            i += 1
            continue
        if "|" in stripped and (stripped.startswith("|") or (i + 1 < len(lines) and _is_separator(lines[i + 1]))):
            run = _take(lines, i, lambda s: "|" in s)
            table = _table(run)
            blocks.extend([table] if table else [TextBlock(text=_clip("\n".join(run), MAX_TEXT_CHARS))])
            i += len(run)
        elif stripped.startswith(">"):
            run = _take(lines, i, lambda s: s.startswith(">"))
            blocks.append(NoteBlock(text=_clip(" ".join(s.strip().lstrip(">").strip() for s in run), MAX_TEXT_CHARS)))
            i += len(run)
        elif _BULLET.match(line) or _NUMBERED.match(line):
            ordered = bool(_NUMBERED.match(line))
            pattern = _NUMBERED if ordered else _BULLET
            run = _take(lines, i, lambda s, p=pattern: bool(p.match(s)))
            blocks.append(_list(run, ordered=ordered))
            i += len(run)
        else:
            heading = _HEADING.match(line)
            if heading:
                blocks.append(TextBlock(text=f"**{heading.group(1).strip().strip('*')}**"))
                i += 1
                continue
            run = _take(lines, i, lambda s: not (s.startswith(">") or s.startswith("|") or _BULLET.match(s)
                                                 or _NUMBERED.match(s) or _HEADING.match(s) or _FENCE.match(s)))
            body = "\n".join(s.strip() for s in run)
            if body:
                blocks.append(TextBlock(text=_clip(body, MAX_TEXT_CHARS)))
            i += max(len(run), 1)
    return _merge_text(blocks)


def _take(lines: list[str], start: int, keep) -> list[str]:
    """Consecutive non-blank lines from `start` that `keep` accepts (always at least the first)."""
    run = [lines[start]]
    for line in lines[start + 1:]:
        if not line.strip() or not keep(line.strip()):
            break
        run.append(line)
    return run


def _is_separator(line: str) -> bool:
    cells = [c for c in _cells(line) if c]
    return bool(cells) and all(_SEPARATOR_CELL.match(c) for c in cells)


def _merge_text(blocks: list[AnswerBlock]) -> list[AnswerBlock]:
    merged: list[AnswerBlock] = []
    for block in blocks:
        if merged and isinstance(block, TextBlock) and isinstance(merged[-1], TextBlock) \
                and not block.text.startswith("**"):
            merged[-1] = TextBlock(text=_clip(merged[-1].text + "\n" + block.text, MAX_TEXT_CHARS))
        else:
            merged.append(block)
    return merged


def _clip(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"
