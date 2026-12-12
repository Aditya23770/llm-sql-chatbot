"""Finds a conversational answer (<reply>...</reply>) in model output, for questions that need no query."""

import re

MAX_REPLY_CHARS = 2000
MAX_SUGGESTIONS = 3
MAX_SUGGESTION_CHARS = 200

_REPLY = re.compile(r"<reply>(.*?)(?:</reply>|$)", re.DOTALL | re.IGNORECASE)
_SQL_TAG = re.compile(r"<sql>", re.IGNORECASE)
_TAGS = re.compile(r"</?[a-z_]+>", re.IGNORECASE)
_SUGGESTIONS = re.compile(r"<suggestions>(.*?)(?:</suggestions>|$)", re.DOTALL | re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s*")


def extract_reply(raw_output: str) -> str | None:
    """Return the reply text, or None when the model wrote a query (a <sql> block always wins)."""
    if _SQL_TAG.search(raw_output):
        return None
    match = _REPLY.search(_SUGGESTIONS.sub("", raw_output))
    if not match:
        return None
    text = _TAGS.sub("", match.group(1)).strip()
    return text[:MAX_REPLY_CHARS].rstrip() or None


def extract_suggestions(raw_output: str) -> list[str]:
    """Follow-up questions from a <suggestions> block: one per line, at most three, plain text."""
    match = _SUGGESTIONS.search(raw_output)
    if not match:
        return []
    out: list[str] = []
    for line in match.group(1).splitlines():
        text = _TAGS.sub("", _BULLET.sub("", line)).strip()
        if text and text not in out:
            out.append(text[:MAX_SUGGESTION_CHARS])
        if len(out) == MAX_SUGGESTIONS:
            break
    return out
