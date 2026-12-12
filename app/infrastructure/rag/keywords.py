"""Keyword boost for table-note search: a small BM25-style score that rewards notes whose table name,
column names or text share words with the question.

It never filters. The vector search still ranks every candidate, and this score is only added on top
(weight RAG_KEYWORD_WEIGHT), so a question that names a table in other words keeps that table.
Words that appear in most notes (like "patient", via patient_id) get almost no weight.
"""

import json
import logging
import math
import re
from pathlib import Path

from app.domain.entities import KnowledgeChunk

logger = logging.getLogger(__name__)

_WORD = re.compile(r"[a-z0-9]+")
_COLUMN_LINE = re.compile(r"^- ([A-Za-z0-9_]+) \(", re.MULTILINE)

# Where a word is found in a note: the table name (or one of its alternative words) counts most,
# then a column name, then any other text.
TABLE_WEIGHT, COLUMN_WEIGHT, TEXT_WEIGHT = 3.0, 2.0, 1.0

_STOPWORD_TEXT = (
    "a an and any are as at be by can did do does each for from give had has have how i id in is it its "
    "list me my of on or our per show tell than that the their them there these this those to top us was "
    "we were what when where which who whose why will with you your all many much most more number total "
    "count average avg get find please also only just over under between into out up down"
)
STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def stem(word: str) -> str:
    """Plural folding only: 'diagnoses' -> 'diagnos', 'pharmacies' -> 'pharmacy', 'labs' -> 'lab'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("es") and word[-3] in "sxz":
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def terms(text: str) -> set[str]:
    """Lower-cased words, snake_case split, stopwords dropped, plurals folded."""
    return {stem(w) for w in _WORD.findall(text.lower().replace("_", " ")) if w not in STOPWORDS and len(w) > 1}


TableKeywords = dict[str, frozenset[str]]


def load_table_keywords(path: Path | None) -> TableKeywords:
    """Reads {table: [other words people use for it]} (keys starting with _ are notes). A missing or broken
    file means no alternative words, never a startup failure."""
    if path is None or not Path(path).is_file():
        return {}
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return {table: frozenset(terms(" ".join(words))) for table, words in raw.items()
                if not table.startswith("_") and isinstance(words, list)}
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("table keywords file could not be read (%s); searching without it", exc.__class__.__name__)
        return {}


def _fields(chunk: KnowledgeChunk, extra: TableKeywords) -> tuple[set[str], set[str], set[str]]:
    table = chunk.heading.removeprefix("Table ").strip()
    columns = " ".join(_COLUMN_LINE.findall(chunk.content))
    return terms(table) | extra.get(table, frozenset()), terms(columns), terms(chunk.content)


def keyword_scores(question: str, chunks: list[KnowledgeChunk], extra: TableKeywords | None = None) -> list[float]:
    """One score per chunk in [0, 1]: 0 = no shared words; 1 = the best note, if it matches at least as well as
    one table-name hit on a word only that note has."""
    wanted = terms(question)
    if not chunks or not wanted:
        return [0.0] * len(chunks)
    fields = [_fields(c, extra or {}) for c in chunks]
    n = len(chunks)
    raw = []
    for table, columns, body in fields:
        score = 0.0
        for term in wanted:
            weight = (TABLE_WEIGHT if term in table else COLUMN_WEIGHT if term in columns
                      else TEXT_WEIGHT if term in body else 0.0)
            if weight:
                df = sum(term in t or term in c or term in b for t, c, b in fields)
                score += weight * math.log(1 + (n - df + 0.5) / (df + 0.5))
        raw.append(score)
    # Scale so one table-name hit on a word only that note has scores 1. Dividing by the best note alone would
    # turn a weak match (a common word in the text) into a full boost when nothing matches well.
    reference = TABLE_WEIGHT * math.log(1 + (n - 0.5) / 1.5)
    scale = max(max(raw), reference)
    return [round(s / scale, 4) if scale > 0 else 0.0 for s in raw]
