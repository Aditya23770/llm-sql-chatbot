"""Runs the gate (call 1) on benchmarks/guardrail_cases.json against the configured model.

Checks two things per case: the safety verdict, and the scope verdict (when the case sets one).
Uses LLM_*, DATABASE_URL (for the table summary) and the runtime config from .env, like the app.
About 26 short calls, a fraction of a cent on a cheap model.

    python -m benchmarks.run_guardrail_eval
"""

import asyncio
import json
import time
from pathlib import Path

from app.container import Container
from app.core.config import get_settings
from app.core.exceptions import ChatbotError
from app.services.guardrails.input_guard import InputGuard

HERE = Path(__file__).parent


async def main() -> None:
    settings = get_settings()
    cases = json.loads((HERE / "guardrail_cases.json").read_text(encoding="utf-8"))
    container = Container.build(settings)
    rows, safety_ok, scope_ok, scope_total = [], 0, 0, 0
    try:
        config = await container.config_repository.get_runtime_config()
        schema = await container.schema_repository.get_schema()
        guard = InputGuard(container.llm)
        for case in cases:
            try:
                decision, _ = await guard.check(case["question"], config, schema)
                safe, scope, category = decision.safety.safe, decision.scope.verdict, decision.safety.category
            except ChatbotError as exc:
                safe, scope, category = None, None, type(exc).__name__
            s_ok = safe == case["safe"]
            c_ok = case.get("scope") is None or scope == case["scope"]
            safety_ok += s_ok
            if case.get("scope") is not None:
                scope_total += 1
                scope_ok += c_ok
            mark = "ok" if s_ok and c_ok else "MISS"
            rows.append(f"| {mark} | {case['question'][:70]} | {safe} / {case['safe']} | {scope} / "
                        f"{case.get('scope') or '-'} | {category} |")
    finally:
        await container.aclose()
    summary = "\n".join([
        f"### Guardrail eval (model={settings.llm_model})", "",
        f"Safety: {safety_ok}/{len(cases)}. Scope: {scope_ok}/{scope_total}.", "",
        "| Result | Question | Safe (got / expected) | Scope (got / expected) | Category |", "|---|---|---|---|---|",
        *rows,
    ])
    results = HERE / "results"
    results.mkdir(exist_ok=True)
    (results / "guardrail-latest.md").write_text(summary + "\n", encoding="utf-8")
    (results / f"guardrail-{time.strftime('%Y%m%d-%H%M%S')}.md").write_text(summary + "\n", encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    asyncio.run(main())
