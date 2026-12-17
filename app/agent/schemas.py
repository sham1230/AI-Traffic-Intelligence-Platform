"""Every data contract the agents use, on one page.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Status = Literal["active", "scheduled", "historical", "unclear"]
Category = Literal["collision", "closure", "construction", "congestion", "transit", "other"]
Severity = Literal["high", "medium", "low", "unknown"]


# ============ Audit ============

class AgentRunMetadata(BaseModel):
    """Audit record for one Claude call."""

    agent: str
    model: str
    prompt_version: str
    request_id: str | None
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    started_at: datetime
    finished_at: datetime


# ============ Agent input: items ============
# Database rows become compact items with short ids ("E12", "A7") and timing
# fields computed in Python (see context.py).

class EventItem(BaseModel):
    """An Ontario 511 event, as the agents see it. Verified, structured data."""

    type: Literal["traffic_event"] = "traffic_event"
    id: str
    source: str
    source_ref: str                  # 511's own event id, for traceability
    roadway: str | None
    direction: str | None
    incident_type: str | None
    incident_subtype: str | None
    severity: str | None
    description: str | None
    lanes_affected: str | None
    is_full_closure: bool | None
    start_date: datetime | None
    planned_end_date: datetime | None
    planned_end_passed: bool | None  # None when 511 gives no planned end
    last_updated: datetime | None
    hours_since_update: float | None


class ArticleItem(BaseModel):
    """A news article, as the agents see it. Contextual reporting, not an official record."""

    type: Literal["article"] = "article"
    id: str
    source: str
    url: str
    title: str
    published_at: datetime | None
    hours_since_published: float | None
    content: str


# The "type" field tells Pydantic which of the two models a dict is.
Item = Annotated[EventItem | ArticleItem, Field(discriminator="type")]


# ============ Curator ============

class CuratedItem(BaseModel):
    item_id: str = Field(description="The id of an input item, e.g. 'E12' or 'A7'.")
    relevance_score: int = Field(description="1 (barely relevant) to 10 (major active disruption on the reader's routes).")
    category: Category
    status: Status
    areas: list[str] = Field(description="GTA areas named or clearly identified in the item.")
    highways: list[str] = Field(description="Highways or major roads named in the item.")
    reason: str = Field(description="One sentence on why this matters to the reader.")


class ExcludedItem(BaseModel):
    item_id: str
    reason: str


class Conflict(BaseModel):
    item_ids: list[str]
    description: str


class CuratorOutput(BaseModel):
    """What Claude returns as the Curator."""

    curated_items: list[CuratedItem] = Field(description="Relevant items, most important first.")
    excluded_items: list[ExcludedItem]
    conflicts: list[Conflict]


class CuratorResult(BaseModel):
    """The Curator's checked output, plus what the next agent and the audit need."""

    output: CuratorOutput
    items: dict[str, Item]  # id -> source item, for the next agent and for traceability
    metadata: AgentRunMetadata | None
    warnings: list[str]


# ============ Digest ============

class DigestEntryDraft(BaseModel):
    headline: str
    summary: str
    status: Status
    severity: Severity
    source_ids: list[str] = Field(description="Ids of every input item this entry is based on.")


class DigestSectionDraft(BaseModel):
    title: str = Field(description="A highway or area, e.g. 'Highway 401' or 'Mississauga'.")
    entries: list[DigestEntryDraft]


class DigestDraft(BaseModel):
    """Returns as the Digest writer."""

    overview: str
    sections: list[DigestSectionDraft]
    review_notes: list[str]


class SourceRef(BaseModel):
    """A citation, built from the input data (never from model output)."""

    id: str
    type: Literal["traffic_event", "article"]
    source: str
    label: str
    url: str
    timestamp: datetime | None


class DigestEntry(DigestEntryDraft):
    verified: bool  # True only if an Ontario 511 event backs this entry
    sources: list[SourceRef]


class DigestSection(BaseModel):
    title: str
    entries: list[DigestEntry]


class TrafficDigest(BaseModel):
    """The finished report the rest of the app uses."""

    generated_at: datetime
    overview: str
    sections: list[DigestSection]
    review_notes: list[str]


class DigestResult(BaseModel):
    digest: TrafficDigest
    metadata: AgentRunMetadata | None
    warnings: list[str]


# ============ Email ============

class EmailDraft(BaseModel):
    """Returns as the Email writer: framing only, never the report body."""

    subject: str
    greeting: str
    intro: str
    sign_off: str


class EmailResult(BaseModel):
    draft: EmailDraft
    metadata: AgentRunMetadata


class EmailContent(BaseModel):
    """The rendered, ready-to-send email."""

    subject: str
    html: str
    text: str
    metadata: AgentRunMetadata | None
