"""Coordinate the AI workflow that turns stored data into a traffic digest.
"""

import logging
from datetime import datetime, timezone

import anthropic
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import config
from app.agent.context import build_items
from app.agent.curator_agent import run_curator
from app.agent.digest_agent import run_digest
from app.agent.llm import AgentError
from app.agent.schemas import AgentRunMetadata, TrafficDigest
from app.database import repository as repo
from app.profiles.user_profile import UserProfile, load_user_profile

logger = logging.getLogger(__name__)

NO_511_NOTE = "No current Ontario 511 events were available; the digest relies on news reports only."


class DigestPipelineResult(BaseModel):
    digest: TrafficDigest
    profile: UserProfile
    article_count: int
    event_count: int
    curated_count: int
    runs: list[AgentRunMetadata]   # audit records, one per Claude call
    warnings: list[str]


def generate_digest(
    session: Session,
    now: datetime | None = None,
    client: anthropic.Anthropic | None = None,
) -> DigestPipelineResult:
    now = now or datetime.now(timezone.utc)

    articles = repo.get_articles_since(session, now - config.ARTICLE_LOOKBACK, limit=config.MAX_ARTICLES)
    events = repo.get_traffic_events_seen_since(session, now - config.EVENT_SEEN_WINDOW)
    profile = load_user_profile(session)
    items = build_items(events, articles, now)
    logger.info("Digest input: %d articles, %d current 511 events", len(articles), len(events))

    curated = run_curator(items, profile, now, client=client)
    logger.info("Curator kept %d of %d items", len(curated.output.curated_items), len(items))

    try:
        digest_result = run_digest(curated, profile, now, client=client)
    except AgentError as exc:
        exc.runs = [m for m in [curated.metadata] if m] + exc.runs  # keep the Curator call in the audit
        raise

    warnings = list(digest_result.warnings)
    if not events:
        # Surface this to the reader, not just the logs.
        warnings.insert(0, NO_511_NOTE)
        digest_result.digest.review_notes.insert(0, NO_511_NOTE)

    return DigestPipelineResult(
        digest=digest_result.digest,
        profile=profile,
        article_count=len(articles),
        event_count=len(events),
        curated_count=len(curated.output.curated_items),
        runs=[m for m in (curated.metadata, digest_result.metadata) if m is not None],
        warnings=warnings,
    )
