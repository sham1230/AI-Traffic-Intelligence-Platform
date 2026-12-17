"""All database reads and writes in one place.
"""

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.database.models import Article, PipelineRun, TrafficEvent, UserProfile
from app.extract.records import ArticleRecord, TrafficEventRecord

# Columns we never overwrite when an existing row is updated.
_IMMUTABLE = {"id", "source", "external_id", "created_at"}


# ---------- Articles ----------

def save_articles(session: Session, articles: list[ArticleRecord]) -> int:
    """Insert articles, skipping any already stored. Returns how many were new.
    """
    if not articles:
        return 0
    stmt = (
        insert(Article)
        .values([a.model_dump() for a in articles])
        .on_conflict_do_nothing(constraint="uq_article_source_external_id")
        .returning(Article.id)
    )
    return len(session.execute(stmt).all())


def get_articles_since(
    session: Session, since: datetime, sources: list[str] | None = None, limit: int = 200
) -> list[Article]:
    """Articles published since `since` (or, if undated, stored since then), newest first."""
    stmt = select(Article).where(
        or_(
            Article.published_at >= since,
            (Article.published_at.is_(None)) & (Article.created_at >= since),
        )
    )
    if sources:
        stmt = stmt.where(Article.source.in_(sources))
    stmt = stmt.order_by(Article.published_at.desc().nulls_last()).limit(limit)
    return list(session.scalars(stmt))


# ---------- Traffic events ----------

def save_traffic_events(session: Session, events: list[TrafficEventRecord]) -> int:
    """Insert new events and refresh existing ones. Returns rows inserted or updated.
    """
    if not events:
        return 0
    stmt = insert(TrafficEvent).values([e.model_dump() for e in events])
    updatable = {c: stmt.excluded[c] for c in TrafficEventRecord.model_fields if c not in _IMMUTABLE}
    stmt = stmt.on_conflict_do_update(
        constraint="uq_event_source_external_id",
        set_={**updatable, "updated_at": func.now()},
    ).returning(TrafficEvent.id)
    # Count RETURNING rows: cursor.rowcount is -1 for ORM-enabled inserts.
    return len(session.execute(stmt).all())



def get_traffic_events_seen_since(session: Session, since: datetime, limit: int = 500) -> list[TrafficEvent]:
    """Events that were present in a 511 fetch at or after `since`.
    """
    stmt = (
        select(TrafficEvent)
        .where(TrafficEvent.updated_at >= since)
        .order_by(TrafficEvent.last_updated.desc().nulls_last())
        .limit(limit)
    )
    return list(session.scalars(stmt))


# ---------- User profile ----------

def save_user_profile(session: Session, name: str, **fields) -> UserProfile:
    """Create the named profile, or update it if it already exists."""
    profile = get_user_profile(session, name)
    if profile is None:
        profile = UserProfile(name=name, **fields)
        session.add(profile)
    else:
        for key, value in fields.items():
            setattr(profile, key, value)
    session.flush()  # assign the id / surface constraint errors now
    return profile


def get_user_profile(session: Session, name: str = "default") -> UserProfile | None:
    return session.scalar(select(UserProfile).where(UserProfile.name == name))


# ---------- Audit ----------

def save_pipeline_run(session: Session, **fields) -> PipelineRun:
    run = PipelineRun(**fields)
    session.add(run)
    session.flush()
    return run


def get_recent_pipeline_runs(session: Session, limit: int = 10) -> list[PipelineRun]:
    return list(session.scalars(select(PipelineRun).order_by(PipelineRun.started_at.desc()).limit(limit)))
