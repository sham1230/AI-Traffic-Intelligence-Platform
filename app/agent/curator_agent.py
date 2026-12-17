"""Curator Agent: decides which items matter to this reader and ranks them.

"""

from datetime import datetime

import anthropic

from app.agent import context, guardrails, prompts
from app.agent.llm import run_structured
from app.agent.schemas import CuratorOutput, CuratorResult, Item
from app.profiles.user_profile import UserProfile


def run_curator(
    items: dict[str, Item],
    profile: UserProfile,
    now: datetime,
    client: anthropic.Anthropic | None = None,
) -> CuratorResult:
    if not items:  # nothing to curate: skip the API call
        empty = CuratorOutput(curated_items=[], excluded_items=[], conflicts=[])
        return CuratorResult(output=empty, items={}, metadata=None, warnings=[])

    raw, metadata = run_structured(
        agent="curator",
        system=prompts.CURATOR_SYSTEM_PROMPT,
        user_content=context.curator_message(items, profile, now),
        output_model=CuratorOutput,
        prompt_version=prompts.CURATOR_PROMPT_VERSION,
        client=client,
    )
    output, warnings = guardrails.check_curator_output(raw, items)
    return CuratorResult(output=output, items=items, metadata=metadata, warnings=warnings)
