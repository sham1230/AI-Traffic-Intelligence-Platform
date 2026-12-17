"""Context building: what each agent is shown, and how.

"""

import json
from datetime import datetime

from app import config
from app.agent.schemas import ArticleItem, CuratorResult, EventItem, Item, TrafficDigest
from app.database.models import Article, TrafficEvent
from app.profiles.user_profile import UserProfile


def to_json(data) -> str:
    """Serialise deterministically: sorted keys, ISO datetimes."""
    return json.dumps(data, indent=1, sort_keys=True, default=str, ensure_ascii=False)


def local(ts: datetime | None) -> datetime | None:
    """The same moment in Toronto local time, e.g. 2026-12-15T22:00:00-05:00."""
    return None if ts is None else ts.astimezone(config.LOCAL_TZ)


def _hours_since(ts: datetime | None, now: datetime) -> float | None:
    return None if ts is None else round((now - ts).total_seconds() / 3600, 1)


# ---------- Database rows -> items ----------

def event_to_item(event: TrafficEvent, now: datetime) -> EventItem:
    return EventItem(
        id=f"E{event.id}",
        source=event.source,
        source_ref=event.external_id,
        roadway=event.roadway,
        direction=event.direction,
        incident_type=event.incident_type,
        incident_subtype=event.incident_subtype,
        severity=event.severity,
        description=event.description,
        lanes_affected=event.lanes_affected,
        is_full_closure=event.is_full_closure,
        start_date=local(event.start_date),
        planned_end_date=local(event.planned_end_date),
        planned_end_passed=None if event.planned_end_date is None else event.planned_end_date < now,
        last_updated=local(event.last_updated),
        hours_since_update=_hours_since(event.last_updated, now),
    )


def article_to_item(article: Article, now: datetime) -> ArticleItem:
    content = article.content or ""
    if len(content) > config.ARTICLE_CONTENT_CHAR_LIMIT:
        content = content[: config.ARTICLE_CONTENT_CHAR_LIMIT] + " [truncated]"
    return ArticleItem(
        id=f"A{article.id}",
        source=article.source,
        url=article.url,
        title=article.title,
        published_at=local(article.published_at),
        hours_since_published=_hours_since(article.published_at, now),
        content=content,
    )


def build_items(events: list[TrafficEvent], articles: list[Article], now: datetime) -> dict[str, Item]:
    items: list[Item] = [event_to_item(e, now) for e in events] + [article_to_item(a, now) for a in articles]
    return {item.id: item for item in items}


# ---------- User messages, one per agent ----------

def _profile_block(profile: UserProfile) -> str:
    return f"<reader_profile>\n{to_json(profile.to_prompt_dict())}\n</reader_profile>"


def _header(profile: UserProfile, now: datetime) -> str:
    return f"<as_of>{local(now).isoformat()}</as_of>\n\n{_profile_block(profile)}\n\n"


def curator_message(items: dict[str, Item], profile: UserProfile, now: datetime) -> str:
    item_dicts = [item.model_dump(mode="json") for item in items.values()]
    return (
        _header(profile, now)
        + f"<items>\n{to_json(item_dicts)}\n</items>\n\n"
        "Curate these items for the reader."
    )


def digest_input(curated: CuratorResult) -> list[dict]:
    """Curated items only, in rank order, each with its source data and the Curator's notes."""
    return [
        {**curated.items[c.item_id].model_dump(mode="json"), "curator": c.model_dump(exclude={"item_id"})}
        for c in curated.output.curated_items
    ]


def digest_message(curated: CuratorResult, profile: UserProfile, now: datetime) -> str:
    conflicts = [c.model_dump() for c in curated.output.conflicts]
    return (
        _header(profile, now)
        + f"<curated_items>\n{to_json(digest_input(curated))}\n</curated_items>\n\n"
        f"<curator_conflicts>\n{to_json(conflicts)}\n</curator_conflicts>\n\n"
        "Write today's traffic digest."
    )


def email_message(digest: TrafficDigest, profile: UserProfile) -> str:
    # The Email writer sees the digest text but not the sources or ids: it has no reason to touch them.
    digest_for_model = digest.model_dump(
        mode="json", exclude={"sections": {"__all__": {"entries": {"__all__": {"sources", "source_ids"}}}}}
    )
    return (
        f"{_profile_block(profile)}\n\n"
        f"<digest>\n{to_json(digest_for_model)}\n</digest>\n\n"
        "Write the subject, greeting, intro and sign-off for this digest email."
    )
