from dataclasses import replace

from app.services.prompt_builder import PromptBuilder
from tests.fakes import DEMO_SCHEMA, default_config


async def test_cot_prompt_has_every_section_and_the_schema():
    config = (await default_config().get_runtime_config()).prompt
    prompt = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA)
    headings = ("## Database schema", "## How to think", "## Rules", "## Edge cases", "## Output format", "## Examples")
    for heading in headings:
        assert heading in prompt
    assert "TABLE customers" in prompt and "<thinking>" in prompt


async def test_direct_mode_drops_reasoning():
    config = replace((await default_config().get_runtime_config()).prompt, reasoning_mode="direct")
    prompt = PromptBuilder().build_system_prompt(config, DEMO_SCHEMA)
    assert "## How to think" not in prompt and "<thinking>" not in prompt
