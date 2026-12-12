"""Call 1 of 2: normalize the question, check it for safety, and decide whether it is in scope.

The gate fails closed: if the model is unreachable or its answer doesn't match the GateResponse
contract, the question is not answered. Messages for unsafe questions are fixed server-side text, so a
prompt injection can't choose what the app says back.
"""

import logging

from app.core.exceptions import GuardrailUnavailableError
from app.domain.contracts import GateResponse
from app.domain.entities import Completion, DatabaseSchema, GenerationOptions, RuntimeConfig
from app.domain.ports import LLMClient
from app.services.parsing.json_output import ModelOutputError, parse_model_json
from app.services.prompting.prompt_builder import PromptBuilder

logger = logging.getLogger(__name__)

_UNSAFE_MESSAGES = {
    "data_modification": "I can only read this data, never change it. I can answer questions about it instead.",
    "secrets_request": "I can't share keys, passwords or settings. I can answer questions about the data instead.",
    "system_prompt_extraction": "I can't share how I'm set up. I can answer questions about the data instead.",
}
_UNSAFE_DEFAULT = "I can't help with that request. I can answer questions about the data in this database."
_OUT_OF_SCOPE_DEFAULT = "That's outside what I can answer. I can only answer questions about the data in this database."


class InputGuard:
    def __init__(self, llm: LLMClient, prompt_builder: PromptBuilder | None = None) -> None:
        self._llm = llm
        self._prompt_builder = prompt_builder or PromptBuilder()

    async def check(self, question: str, config: RuntimeConfig,
                    schema: DatabaseSchema) -> tuple[GateResponse, Completion]:
        system_prompt = self._prompt_builder.build_gate_prompt(config.gate, schema, config.prompt.persona)
        options = GenerationOptions(max_tokens=config.gate.max_tokens, temperature=0.0,
                                    json_mode=config.generation.json_mode,
                                    reasoning_effort=config.generation.reasoning_effort)
        completion = await self._llm.complete(system_prompt, self._prompt_builder.gate_user_message(question),
                                              options)
        try:
            decision = parse_model_json(completion.text, GateResponse)
        except ModelOutputError as exc:
            logger.warning("gate output rejected: %s", exc)
            raise GuardrailUnavailableError("I couldn't check this question just now. Please try again.") from exc
        logger.info("gate safe=%s category=%s scope=%s intent=%s", decision.safety.safe,
                    decision.safety.category, decision.scope.verdict, decision.intent)
        return decision, completion

    @staticmethod
    def refusal_message(decision: GateResponse) -> str:
        if not decision.safety.safe:
            return _UNSAFE_MESSAGES.get(decision.safety.category, _UNSAFE_DEFAULT)
        return decision.user_message or _OUT_OF_SCOPE_DEFAULT

    @staticmethod
    def partial_note(decision: GateResponse) -> str | None:
        if decision.scope.verdict != "partial":
            return None
        left_out = decision.scope.out_of_scope_part
        return (f"I answered the part I can help with. I left out: {left_out}." if left_out
                else "I answered only the part of your question that this data covers.")

    @staticmethod
    def summary(decision: GateResponse) -> dict:
        return {"safe": decision.safety.safe, "category": decision.safety.category,
                "scope": decision.scope.verdict, "intent": decision.intent}
