"""Guardrails: check what the model returned against what it was given.

Structured outputs guarantee the shape of an answer. They don't guarantee
it's grounded. Each check here compares model output with the input:

"""

import logging
import re
from datetime import datetime

from app import config
from app.agent.schemas import (
    CuratedItem, CuratorOutput, CuratorResult, DigestDraft, DigestEntry, DigestEntryDraft,
    DigestSection, Item, SourceRef, TrafficDigest,
)

logger = logging.getLogger(__name__)

ONTARIO_511_URL = "https://511on.ca/"


def _log(warnings: list[str]) -> list[str]:
    for w in warnings:
        logger.warning(w)
    return warnings


# ---------- Shared rules ----------

def supports_active(item: Item) -> bool:
    """Can this item, on its own, justify calling something active right now?

    - A 511 event reaching the agents was listed by 511 in the last few hours
      (see repository.get_traffic_events_seen_since). It supports "active"
      unless its planned end time has already passed.
    - A news article supports "active" only if it is very recent: an older
      report describes what happened, not what is happening.
    """
    if item.type == "traffic_event":
        return item.planned_end_passed is not True
    return item.hours_since_published is not None and item.hours_since_published <= config.ARTICLE_ACTIVE_MAX_HOURS


_HIGHWAY_RE = re.compile(r"\b(?:hwy|highway)\.?\s*(\d{1,3})\b", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\b(" + "|".join(config.GTA_HIGHWAY_NUMBERS) + r")\b")
_NAMED_ROADS = {
    "QEW": re.compile(r"\bQEW\b|Queen Elizabeth Way", re.IGNORECASE),
    "Gardiner": re.compile(r"\bGardiner\b", re.IGNORECASE),
    "DVP": re.compile(r"\bDVP\b|Don Valley Parkway", re.IGNORECASE),
}


def road_mentions(text: str) -> set[str]:
    """Highways and major roads named in a piece of text, normalised ('Hwy 401' -> '401')."""
    found = {m.group(1) for m in _HIGHWAY_RE.finditer(text)} | set(_NUMBER_RE.findall(text))
    found |= {name for name, pattern in _NAMED_ROADS.items() if pattern.search(text)}
    return found


_ID_RE = re.compile(r"\b[EA]\d+\b")


def describe(item: Item) -> str:
    """How an item is named in text a person reads, e.g. 'the Ontario 511 report on HWY 427'."""
    if item.type == "traffic_event":
        where = " ".join(p for p in (item.roadway, item.direction) if p) or "a GTA road"
        return f"the Ontario 511 report on {where}"
    return f'the news report "{item.title}"'


def replace_ids(text: str, items: dict[str, Item]) -> str:
    """Swap any known item id in reader-facing text for its description; leave other text alone."""
    return _ID_RE.sub(lambda m: describe(items[m.group()]) if m.group() in items else m.group(), text)


def _item_text(item: Item) -> str:
    if item.type == "traffic_event":
        return " ".join(filter(None, [item.roadway, item.description, item.lanes_affected]))
    return f"{item.title} {item.content}"


# ---------- Curator ----------

def check_curator_output(
    output: CuratorOutput, items: dict[str, Item]
) -> tuple[CuratorOutput, list[str]]:
    warnings: list[str] = []
    seen: set[str] = set()
    curated: list[CuratedItem] = []

    for item in output.curated_items:
        if item.item_id not in items:
            warnings.append(f"Curator referenced unknown id {item.item_id!r}; dropped.")
            continue
        if item.item_id in seen:
            warnings.append(f"Curator listed {item.item_id} twice; kept the first.")
            continue
        seen.add(item.item_id)
        update = {"relevance_score": max(1, min(10, item.relevance_score))}
        if item.status == "active" and not supports_active(items[item.item_id]):
            warnings.append(f"Curator marked {item.item_id} active but its source doesn't support that; set to unclear.")
            update["status"] = "unclear"
        curated.append(item.model_copy(update=update))

    # Highest score first; stable sort keeps the model's order for ties.
    curated.sort(key=lambda i: i.relevance_score, reverse=True)

    excluded = [e for e in output.excluded_items if e.item_id in items and e.item_id not in seen]
    missing = sorted(set(items) - seen - {e.item_id for e in excluded})
    if missing:
        warnings.append(f"Curator did not account for: {', '.join(missing)}")

    conflicts = []
    for c in output.conflicts:
        ids = [i for i in c.item_ids if i in items]
        if ids:
            conflicts.append(c.model_copy(update={"item_ids": ids}))

    return CuratorOutput(curated_items=curated, excluded_items=excluded, conflicts=conflicts), _log(warnings)


# ---------- Digest ----------

def source_ref(item: Item) -> SourceRef:
    """Build a citation from the input item, so links can never be model-invented."""
    if item.type == "article":
        return SourceRef(id=item.id, type="article", source=item.source,
                         label=item.title, url=item.url, timestamp=item.published_at)
    label = " ".join(p for p in (item.roadway, item.direction) if p) or "Traffic event"
    return SourceRef(id=item.id, type="traffic_event", source=item.source,
                     label=f"Ontario 511: {label} (event {item.source_ref})",
                     url=ONTARIO_511_URL, timestamp=item.last_updated)


def _check_entry(
    entry: DigestEntryDraft, items: dict[str, Item], allowed: set[str]
) -> tuple[DigestEntry | None, list[str], list[str]]:
    """Check one entry. Returns (entry or None if dropped, warnings, review notes)."""
    warnings: list[str] = []
    notes: list[str] = []

    unknown = [i for i in entry.source_ids if i not in allowed]
    if unknown:
        warnings.append(f"Digest entry {entry.headline!r} cited unknown ids {unknown}; removed them.")
    ids = list(dict.fromkeys(i for i in entry.source_ids if i in allowed))  # dedupe, keep order
    if not ids:
        warnings.append(f"Digest entry {entry.headline!r} has no valid source; dropped.")
        return None, warnings, notes

    sources = [items[i] for i in ids]
    status = entry.status
    if status == "active" and not any(supports_active(s) for s in sources):
        status = "unclear"
        warnings.append(f"Digest entry {entry.headline!r} was active without current sources; set to unclear.")
        notes.append(f"\"{entry.headline}\": the sources don't confirm this is still happening, so it's shown as status unclear.")

    unsupported_roads = road_mentions(f"{entry.headline} {entry.summary}") - road_mentions(
        " ".join(_item_text(s) for s in sources)
    )
    if unsupported_roads:
        roads = ", ".join(sorted(unsupported_roads))
        warnings.append(f"Digest entry {entry.headline!r} names roads its sources don't mention: {roads}.")
        notes.append(f"\"{entry.headline}\" mentions {roads}, which its sources don't name. Please check before relying on it.")

    checked = DigestEntry(
        **entry.model_dump(exclude={"source_ids", "status", "headline", "summary"}),
        headline=replace_ids(entry.headline, items),
        summary=replace_ids(entry.summary, items),
        status=status,
        source_ids=ids,
        verified=any(s.type == "traffic_event" for s in sources),
        sources=[source_ref(s) for s in sources],
    )
    return checked, warnings, notes


def finalize_digest(draft: DigestDraft, curated: CuratorResult, now: datetime) -> tuple[TrafficDigest, list[str]]:
    warnings: list[str] = []
    review_notes = list(draft.review_notes)
    allowed = {c.item_id for c in curated.output.curated_items}

    sections: list[DigestSection] = []
    for section in draft.sections:
        entries = []
        for entry in section.entries:
            checked, entry_warnings, entry_notes = _check_entry(entry, curated.items, allowed)
            warnings += entry_warnings
            review_notes += entry_notes
            if checked:
                entries.append(checked)
        if entries:
            sections.append(DigestSection(title=section.title, entries=entries))

    for conflict in curated.output.conflicts:
        labels = "; ".join(source_ref(curated.items[i]).label for i in conflict.item_ids)
        note = f"Conflicting sources ({labels}): {conflict.description}"
        if note not in review_notes:
            review_notes.append(note)

    digest = TrafficDigest(
        generated_at=now,
        overview=replace_ids(draft.overview, curated.items),
        sections=sections,
        review_notes=[replace_ids(n, curated.items) for n in review_notes],
    )
    return digest, _log(warnings)
