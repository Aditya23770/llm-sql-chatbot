from dataclasses import replace

from app.services.prompting.prompt_builder import PromptBuilder
from tests.fakes import DEMO_SCHEMA, default_config


async def test_cot_prompt_has_every_section_and_the_schema():
    config = (await default_config().get_runtime_config()).prompt
    prompt = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA)
    headings = ("## Database schema", "## How to think", "## Rules", "## Edge cases", "## Output format", "## Examples")
    for heading in headings:
        assert heading in prompt
    assert "TABLE customers" in prompt and '"reasoning": ' in prompt


async def test_direct_mode_drops_reasoning():
    config = replace((await default_config().get_runtime_config()).prompt, reasoning_mode="direct")
    prompt = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA)
    assert "## How to think" not in prompt and "\"reasoning\"" not in prompt.split("## Output format")[1]


async def test_conversational_examples_advisor_and_follow_ups_are_rendered():
    config = (await default_config().get_runtime_config()).prompt
    prompt = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA)
    assert "## Advisor skill" in prompt
    assert '"reply": "I can answer questions' in prompt and '"suggestions": [' in prompt
    assert "<reply>" not in prompt and "<sql>" not in prompt  # examples are JSON, matching the contract


async def test_knowledge_is_included_only_when_retrieved():
    from app.domain.entities import KnowledgeChunk

    config = (await default_config().get_runtime_config()).prompt
    plain = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA)
    assert "## Project knowledge" not in plain
    chunk = KnowledgeChunk("01-project-overview.md", "Overview", "Built with FastAPI.")
    with_kb = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA, [chunk])
    assert "## Project knowledge" in with_kb and "[01-project-overview.md / Overview]\nBuilt with FastAPI." in with_kb
