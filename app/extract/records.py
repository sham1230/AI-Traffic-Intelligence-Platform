"""Typed records that flow from extraction to storage.

Extractors return these instead of plain dicts, so each function's signature
says exactly what it produces, and bad data fails where it's created. Field
names match the database columns, so the repository can insert
`record.model_dump()` directly.
"""

from datetime import datetime

from pydantic import BaseModel


class ArticleRecord(BaseModel):
    """One news article from an RSS feed."""

    source: str
    external_id: str
    title: str
    url: str
    published_at: datetime | None = None
    content: str = ""


class TrafficEventRecord(BaseModel):
    """One Ontario 511 traffic event. Fields 511 leaves out stay None, never guessed."""

    source: str
    external_id: str
    roadway: str | None = None
    direction: str | None = None
    incident_type: str | None = None  # roadwork | closures | accidentsAndIncidents
    incident_subtype: str | None = None
    severity: str | None = None
    description: str | None = None
    lanes_affected: str | None = None
    is_full_closure: bool | None = None
    latitude: float | None = None
    longitude: float | None = None
    start_date: datetime | None = None
    planned_end_date: datetime | None = None
    last_updated: datetime | None = None


class IngestResult(BaseModel):
    """What one source's ingestion did. `error` is set if the source couldn't be read."""

    source: str
    fetched: int = 0
    saved: int = 0
    error: str | None = None
