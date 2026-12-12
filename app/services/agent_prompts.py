"""Assembles the two-stage prompts from templates in prompts/*.txt plus the runtime config.

The fixed scaffolding (ReAct grammar, decision rules, output format) lives in prompts/ as editable .txt
files for easy navigation. The variable content (role, rules, advisor voice) still comes from the Redis
runtime config, and the live schema is rendered in code.
"""

from collections.abc import Sequence
from functools import lru_cache
from string import Template

from app.core.config import PROJECT_ROOT
from app.domain.contracts import MemoryTurn
from app.domain.entities import DatabaseSchema, KnowledgeChunk, PromptConfig
from app.services.prompting.prompt_builder import PromptBuilder, render_persona

PROMPTS_DIR = PROJECT_ROOT / "prompts"
_builder = PromptBuilder()


@lru_cache(maxsize=8)
def _template(name: str) -> Template:
    return Template((PROMPTS_DIR / name).read_text(encoding="utf-8"))


def normalizer_prompt(config: PromptConfig, memory: Sequence[MemoryTurn] = ()) -> str:
    """The fixed system prompt. It never varies per question, so the provider can cache it; the
    conversation history goes in the user turn (normalizer_user_message)."""
    return _template("normalizer_system.txt").safe_substitute(
        persona=render_persona(config.persona),
        role=_section("What the data covers", config.role),
    ).strip() + "\n"


def normalizer_user_message(question: str, memory: Sequence[MemoryTurn]) -> str:
    history = _section("Recent conversation (for resolving references only)", _history(memory))
    return f"{history}\n\n## Latest message\n{question}" if history else question


def agent_system_prompt(config: PromptConfig, schema: DatabaseSchema) -> str:
    """Role, schema, rules and grammar: the same for every question on a dataset, so the provider's prefix
    cache can reuse it. Per-question context (retrieved knowledge) goes in the user turn."""
    return _template("agent_system.txt").safe_substitute(
        persona=render_persona(config.persona),
        role=config.role,
        schema=_builder.render_schema(schema),
        rules=_numbered(config.rules),
        advisor=_section("Voice", _numbered(config.advisor)),
    ).strip() + "\n"


def agent_user_message(question: str, knowledge: Sequence[KnowledgeChunk] = ()) -> str:
    knowledge_text = "\n\n".join(f"[{k.heading}]\n{k.content}" for k in knowledge)
    section = _section("Relevant schema details (retrieved for this question)", knowledge_text)
    return f"{section}\n\nQuestion: {question}" if section else f"Question: {question}"


_CONVERSATION_GUIDES = {
    "explore": (
        "This is their first message of the session and they want to know what they can do. Introduce yourself "
        "in one sentence, in your own words rather than a stock greeting, then show "
        "what is worth exploring using the tables below: for each, say in plain words what it can tell them and "
        "give one example question. Use different angles, such as a trend, a ranking and a comparison. End "
        "with a short note that they can ask you to explain every table and its columns."
    ),
    "explore_followup": (
        "They are already in a conversation with you (see the recent conversation below) and now ask what else "
        "they can do. Do not introduce yourself, greet them or list your abilities: that reads as a canned "
        "answer. In two or three sentences, react to what they have actually been asking: what it opens up, a "
        "deeper cut of the same thing, or a nearby question they haven't tried, using the tables below. Shape "
        "the reply around their questions, not a fixed format, and keep it to one short <text> block with no "
        "list. The suggestions should follow on from their questions."
    ),
    "chat": (
        "Reply naturally to what they said, in one to three sentences and in your own voice. If it fits, offer "
        "one idea worth exploring from the tables below. Don't list everything you can do."
    ),
}


def conversation_system_prompt(config: PromptConfig, kind: str) -> str:
    """For messages that need no data (explore / chat): the persona talks, nothing is queried."""
    return _template("conversation_system.txt").safe_substitute(
        persona=render_persona(config.persona),
        role=config.role,
        guide=_section("This message", _CONVERSATION_GUIDES.get(kind, _CONVERSATION_GUIDES["chat"])),
    ).strip() + "\n"


def conversation_user_message(message: str, table_notes: Sequence[tuple[str, str]],
                              memory: Sequence[MemoryTurn] = (), related: bool = False) -> str:
    notes = "\n\n".join(f"[Table {name}]\n{note}" for name, note in table_notes)
    title = ("Tables to draw on (related to what they asked, plus one fresh angle)" if related
             else "Tables to draw on (picked at random for this reply)")
    parts = [_section("Recent conversation", _history(memory)), _section(title, notes), f"Message: {message}"]
    return "\n\n".join(p for p in parts if p)


CONVERSATION_INSTRUCTION = (
    "Write your reply now as typed blocks (<text>, <list>, <note>), then the <suggestions> block. "
    "No figures from the data and no SQL."
)
FOLLOWUP_INSTRUCTION = (
    "Write your reply now: two or three sentences in a single <text> block, with no list and no greeting, "
    "then the <suggestions> block. No figures from the data and no SQL."
)


# -- Overview: questions about the tables and columns themselves -----------------------------------------

def render_catalog(schema: DatabaseSchema) -> str:
    """One line per table: its name, what it holds, and its column names. Short on purpose; the detailed
    notes are fetched only when the model asks for them."""
    lines = []
    for table in schema.tables:
        about = f" -- {table.description}" if table.description else ""
        columns = ", ".join(c.name for c in table.columns)
        lines.append(f"{table.name}{about}\n  columns: {columns}")
    return "\n".join(lines)


def overview_system_prompt(config: PromptConfig) -> str:
    return _template("overview_system.txt").safe_substitute(
        persona=render_persona(config.persona),
        role=config.role,
    ).strip() + "\n"


def overview_user_message(message: str, catalog: str, table_count: int) -> str:
    title = f"Every table in the database ({table_count} tables, so a full tour covers all {table_count})"
    return f"{_section(title, catalog)}\n\nMessage: {message}"


def overview_notes_message(notes: Sequence[tuple[str, str]]) -> str:
    body = "\n\n".join(f"[Table {name}]\n{note}" for name, note in notes)
    return _section("Detailed notes you asked for", body) + "\n\nAsk for more with <fetch> if you need it, or <ready/>."


OVERVIEW_INSTRUCTION = (
    "This is Step 2: the lookups are over, so do not ask for anything more and do not repeat your decision. "
    "Write the explanation itself now, as typed blocks (<text>, <list>, <note>), then the <suggestions> block. "
    "Cover every table the message is about, and skip none of them. No figures from the data and no SQL."
)


def answer_instruction() -> str:
    return _template("answer_instruction.txt").template.strip()


# Backwards-friendly module constant (loaded once).
ANSWER_INSTRUCTION = answer_instruction()


def _history(memory: Sequence[MemoryTurn]) -> str:
    lines: list[str] = []
    for turn in memory:
        lines.append(f"Earlier question: {turn.question}")
        if turn.analysis:
            lines.append(f"Earlier answer (summary): {turn.analysis}")
    return "\n".join(lines)


def _section(title: str, body: str) -> str:
    return f"## {title}\n{body}" if body and body.strip() else ""


def _numbered(items: tuple[str, ...]) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, start=1))
