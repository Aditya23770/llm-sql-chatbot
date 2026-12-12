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
        "They want to know what they can do here. Introduce yourself in one sentence, then show what is worth "
        "exploring using the tables below: for each, say in plain words what it can tell them and give one "
        "example question. Use different angles, such as a trend, a ranking and a comparison."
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


def conversation_user_message(message: str, table_notes: Sequence[tuple[str, str]]) -> str:
    notes = "\n\n".join(f"[Table {name}]\n{note}" for name, note in table_notes)
    section = _section("Tables to draw on (picked at random for this reply)", notes)
    return f"{section}\n\nMessage: {message}" if section else f"Message: {message}"


CONVERSATION_INSTRUCTION = (
    "Write your reply now as typed blocks (<text>, <list>, <note>), then the <suggestions> block. "
    "No figures from the data and no SQL."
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
