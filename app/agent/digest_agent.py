"""Digest Agent: turns the Curator's selection into an organised traffic report.
The model writes the prose and chooses the grouping. """

from datetime import datetime

import anthropic

from app.agent import context, guardrails, prompts
from app.agent.llm import run_structured
from app.agent.schemas import CuratorResult, DigestDraft, DigestResult, TrafficDigest
from app.profiles.user_profile import UserProfile

QUIET_DAY_OVERVIEW = "No significant traffic developments were found for your areas today."


def run_digest(
    curated: CuratorResult,
    profile: UserProfile,
    now: datetime,
    client: anthropic.Anthropic | None = None,
) -> DigestResult:
    if not curated.output.curated_items:  # nothing to report: skip the API call
        digest = TrafficDigest(generated_at=now, overview=QUIET_DAY_OVERVIEW, sections=[], review_notes=[])
        return DigestResult(digest=digest, metadata=None, warnings=list(curated.warnings))

    draft, metadata = run_structured(
        agent="digest",
        system=prompts.DIGEST_SYSTEM_PROMPT,
        user_content=context.digest_message(curated, profile, now),
        output_model=DigestDraft,
        prompt_version=prompts.DIGEST_PROMPT_VERSION,
        client=client,
    )
    digest, warnings = guardrails.finalize_digest(draft, curated, now)
    return DigestResult(digest=digest, metadata=metadata, warnings=curated.warnings + warnings)
