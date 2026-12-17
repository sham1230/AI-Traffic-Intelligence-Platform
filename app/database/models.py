"""SQLAlchemy ORM models.
"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Article(Base):
    """A news article from an RSS feed (contextual reporting, not verified incident data)."""

    __tablename__ = "articles"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_article_source_external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(50), index=True)
    external_id: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrafficEvent(Base):
    """A structured traffic event from Ontario 511 (verified, machine-reported data)."""

    __tablename__ = "traffic_events"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_event_source_external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(50), index=True)
    external_id: Mapped[str] = mapped_column(String(100))
    roadway: Mapped[str | None] = mapped_column(String(200))
    direction: Mapped[str | None] = mapped_column(String(50))
    incident_type: Mapped[str | None] = mapped_column(String(100))
    incident_subtype: Mapped[str | None] = mapped_column(String(200))
    severity: Mapped[str | None] = mapped_column(String(50))
    description: Mapped[str | None] = mapped_column(Text)
    lanes_affected: Mapped[str | None] = mapped_column(String(200))
    is_full_closure: Mapped[bool | None]
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    planned_end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_updated: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UserProfile(Base):
    """Stored reader preferences. v1 uses a single profile, looked up by name."""

    __tablename__ = "user_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    preferred_areas: Mapped[list[str]] = mapped_column(JSON, default=list)      # e.g. ["Toronto", "Milton"]
    preferred_highways: Mapped[list[str]] = mapped_column(JSON, default=list)   # e.g. ["HWY 401", "QEW"]
    traffic_interests: Mapped[list[str]] = mapped_column(JSON, default=list)    # e.g. ["collisions", "closures"]
    reporting_style: Mapped[str] = mapped_column(String(50), default="concise")
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)               # free-form extras
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PipelineRun(Base):
    """Audit record for one digest run, successful or not.

    Answers, after the fact: what went in, which model and prompt versions ran,
    what the guardrails changed or flagged, what was sent, and what failed.
    The full digest (with source ids, links and timestamps) is stored, so any
    sentence in an email can be traced back to the items behind it.
    """

    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))           # sent | dry_run | failed
    article_count: Mapped[int] = mapped_column(default=0)
    event_count: Mapped[int] = mapped_column(default=0)
    curated_count: Mapped[int] = mapped_column(default=0)
    agent_runs: Mapped[list[dict]] = mapped_column(JSON, default=list)   # AgentRunMetadata per Claude call
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)      # guardrail and pipeline warnings
    review_notes: Mapped[list[str]] = mapped_column(JSON, default=list)  # what the reader was asked to check
    digest: Mapped[dict | None] = mapped_column(JSON)
    email_subject: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
