"""Email Agent: writes the personalised framing around the digest.
"""

import anthropic

from app.agent import context, prompts
from app.agent.llm import run_structured
from app.agent.schemas import EmailDraft, EmailResult, TrafficDigest
from app.profiles.user_profile import UserProfile


def run_email(
    digest: TrafficDigest,
    profile: UserProfile,
    client: anthropic.Anthropic | None = None,
) -> EmailResult:
    draft, metadata = run_structured(
        agent="email",
        system=prompts.EMAIL_SYSTEM_PROMPT,
        user_content=context.email_message(digest, profile),
        output_model=EmailDraft,
        prompt_version=prompts.EMAIL_PROMPT_VERSION,
        client=client,
    )
    return EmailResult(draft=draft, metadata=metadata)
