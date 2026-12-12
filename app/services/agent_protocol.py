"""The text (ReAct) protocol the reasoning model speaks. No native tool-calling is used, so this works
on any OpenAI-compatible chat model regardless of its function-calling support.

Phase A (gather) - each assistant turn is a short status line plus exactly one action:
    <status>Looking at appointments</status>
    <sql purpose="display">SELECT ...</sql>     run a query (purpose: display | analysis)
    <fetch>table or topic</fetch>                 pull more schema context
    <ready/>                                      done gathering; go write the answer

Phase B (answer) - one streamed turn: the answer as typed blocks (<text>, <list>, <table>, <stats>,
<note>; see app/services/parsing/answer_blocks.py), then
    <suggestions>
    follow-up one
    follow-up two
    </suggestions>

Parsing is lenient (open-weight models are not perfectly obedient): a missing status is fine, and a bare
SELECT with no tags is treated as a display query so a stray answer still makes progress.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_STATUS = re.compile(r"<status>(.*?)</status>", re.DOTALL | re.IGNORECASE)
_SQL = re.compile(r"<sql(?:\s+purpose\s*=\s*[\"']?(display|analysis)[\"']?)?\s*>(.*?)(?:</sql>|$)",
                  re.DOTALL | re.IGNORECASE)
_FETCH = re.compile(r"<fetch>(.*?)(?:</fetch>|$)", re.DOTALL | re.IGNORECASE)
_READY = re.compile(r"<ready\s*/?>", re.IGNORECASE)
_REPLY = re.compile(r"<reply>(.*?)(?:</reply>|$)", re.DOTALL | re.IGNORECASE)
# Models sometimes write "< suggestions>" or "</ suggestions >", so spaces inside the brackets are allowed.
_SUGGESTIONS = re.compile(r"<\s*suggestions\s*>(.*?)(?:<\s*/\s*suggestions\s*>|$)", re.DOTALL | re.IGNORECASE)
_TAGS = re.compile(r"<\s*/?\s*[a-z_]+(?:\s[^>]*)?>", re.IGNORECASE)
# A pasted query in the answer: a paragraph that starts with upper-case SELECT/WITH and has a FROM.
# Upper case only, so prose like "With 12 visits from..." is kept.
_SQL_START = re.compile(r"^\s*(?:```(?:sql)?\s*)?(?:SELECT|WITH)\b")
_PARTIAL_TAG = re.compile(r"<\s*/?\s*[a-z_]*\s*$", re.IGNORECASE)  # a tag cut off mid-stream
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")
# A bare query must BEGIN a line with SELECT/WITH (not match the word mid-sentence, which turned prose
# like "...with 127 consultations..." into a query). The FROM check below rejects "With which doctor...".
_BARE_SELECT = re.compile(r"^[ \t]*(WITH|SELECT)\b", re.IGNORECASE | re.MULTILINE)
_HAS_FROM = re.compile(r"\bFROM\b", re.IGNORECASE)

MAX_STATUS_CHARS = 120
MAX_SUGGESTIONS = 3
MAX_SUGGESTION_CHARS = 200


@dataclass(frozen=True)
class Action:
    kind: str  # sql | fetch | ready
    status: str = ""
    sql: str = ""
    purpose: str = "display"  # display | analysis
    fetch: str = ""


def parse_action(text: str) -> Action:
    """Interpret one gather-phase turn. Precedence: sql > fetch > ready, else ready (nothing to do)."""
    status = _clean_status(text)

    sql_match = _SQL.search(text)
    if sql_match:
        purpose = (sql_match.group(1) or "display").lower()
        return Action(kind="sql", status=status, sql=sql_match.group(2).strip(), purpose=purpose)

    fetch_match = _FETCH.search(text)
    if fetch_match and fetch_match.group(1).strip():
        return Action(kind="fetch", status=status, fetch=fetch_match.group(1).strip())

    # A <reply> (or a bare <ready/>) means the model is done gathering and wants to answer.
    if _READY.search(text) or _REPLY.search(text):
        return Action(kind="ready", status=status)

    # Lenient fallback: a bare SELECT/WITH that starts a line and has a FROM is a display query.
    stripped = _TAGS.sub("", text).strip()
    start = _BARE_SELECT.search(stripped)
    if start:
        candidate = stripped[start.start():].strip()
        if _HAS_FROM.search(candidate):
            return Action(kind="sql", status=status, sql=candidate, purpose="display")

    return Action(kind="ready", status=status)


def answer_source(text: str) -> str:
    """The answer with its block tags kept, for the block parser: no <suggestions> block, no pasted SQL."""
    body = _SUGGESTIONS.sub("", text)
    paragraphs = re.split(r"\n\s*\n", body)
    body = "\n\n".join(p for p in paragraphs if not (_SQL_START.match(_TAGS.sub("", p).lstrip())
                                                       and _HAS_FROM.search(p)))
    return body.replace("```sql", "").replace("```", "").strip()


def extract_analysis(text: str) -> str:
    """The answer as plain text (block tags and stray tags removed), for memory, evals and old clients."""
    return _PARTIAL_TAG.sub("", _TAGS.sub("", answer_source(text))).strip()


def extract_suggestions(text: str) -> list[str]:
    """Up to three follow-up questions from a <suggestions> block, one per line."""
    match = _SUGGESTIONS.search(text)
    if not match:
        return []
    out: list[str] = []
    for line in match.group(1).splitlines():
        cleaned = _TAGS.sub("", _BULLET.sub("", line)).strip()
        if cleaned and cleaned not in out:
            out.append(cleaned[:MAX_SUGGESTION_CHARS])
        if len(out) == MAX_SUGGESTIONS:
            break
    return out


def _clean_status(text: str) -> str:
    match = _STATUS.search(text)
    if not match:
        return ""
    return _TAGS.sub("", match.group(1)).strip()[:MAX_STATUS_CHARS]
