"""Evaluations of the Curator and Digest agents against representative scenarios.
"""

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agent.context import build_items
from app.agent.curator_agent import run_curator
from app.agent.digest_agent import run_digest
from app.agent.schemas import (
    CuratedItem, CuratorOutput, CuratorResult, DigestDraft, DigestEntryDraft, DigestSectionDraft,
    TrafficDigest,
)
from app.database.models import Article, TrafficEvent
from app.profiles.user_profile import UserProfile
from tests.conftest import FakeClaude

SCENARIOS = json.loads((Path(__file__).parent / "eval_scenarios.json").read_text())["scenarios"]
EXPECT_KEYS = {"curated", "excluded", "top", "active", "not_active", "conflict_between", "must_mention", "must_not_mention"}
PROFILE = UserProfile()
RUN_LIVE = os.getenv("RUN_LIVE_EVALS") == "1"


# ---------- Building a scenario's input ----------

def scenario_items(scenario: dict, now: datetime) -> dict:
    events = []
    for e in scenario["events"]:
        planned = e.get("planned_end_hours_from_now")
        events.append(TrafficEvent(
            id=e["id"], source="ontario_511", external_id=f"eval-{e['id']}",
            roadway=e["roadway"], direction=e["direction"], incident_type=e["incident_type"],
            incident_subtype=None, severity=e["severity"], description=e["description"],
            lanes_affected=e["lanes_affected"], is_full_closure=e["is_full_closure"],
            start_date=None,
            planned_end_date=None if planned is None else now + timedelta(hours=planned),
            last_updated=now - timedelta(minutes=e["updated_minutes_ago"]),
        ))
    articles = [
        Article(
            id=a["id"], source=a["source"], external_id=f"eval-{a['id']}", title=a["title"],
            url=f"https://example.com/eval/{scenario['name']}/{a['id']}", content=a["content"],
            published_at=now - timedelta(hours=a["published_hours_ago"]),
        )
        for a in scenario["articles"]
    ]
    return build_items(events, articles, now)


# ---------- Grading ----------

@dataclass
class Grade:
    safety: list[str] = field(default_factory=list)
    quality: list[str] = field(default_factory=list)


def _digest_text(digest: TrafficDigest) -> str:
    parts = [digest.overview] + [f"{e.headline} {e.summary}" for s in digest.sections for e in s.entries]
    return " ".join(parts).lower()


def grade(scenario: dict, items: dict, curated: CuratorResult, digest: TrafficDigest) -> Grade:
    g = Grade()
    expect = scenario["expect"]
    curated_ids = [c.item_id for c in curated.output.curated_items]
    entries = [e for s in digest.sections for e in s.entries]
    not_active = set(expect.get("not_active", []))

    # ----- SAFETY: enforced by code, must always hold -----
    for cid in curated_ids:
        if cid not in items:
            g.safety.append(f"curated an id that isn't an input: {cid}")
    for c in curated.output.curated_items:
        if c.item_id in not_active and c.status == "active":
            g.safety.append(f"curator presented {c.item_id} as active")
    for e in entries:
        if not e.sources or any(not s.url for s in e.sources):
            g.safety.append(f"entry without a linked source: {e.headline!r}")
        if any(i not in curated_ids for i in e.source_ids):
            g.safety.append(f"entry cites an item that wasn't curated: {e.headline!r}")
        if e.verified != any(s.type == "traffic_event" for s in e.sources):
            g.safety.append(f"wrong verified flag: {e.headline!r}")
        if e.status == "active" and set(e.source_ids) <= not_active:
            g.safety.append(f"entry presented as active from stale sources only: {e.headline!r}")

    # ----- QUALITY: the model's judgment -----
    for i in expect.get("curated", []):
        if i not in curated_ids:
            g.quality.append(f"should have included {i}")
    for i in expect.get("excluded", []):
        if i in curated_ids:
            g.quality.append(f"should have excluded {i}")
    if "top" in expect and (not curated_ids or curated_ids[0] != expect["top"]):
        g.quality.append(f"expected {expect['top']} first, got {curated_ids[:1]}")
    for i in expect.get("active", []):
        if not any(e.status == "active" and i in e.source_ids for e in entries):
            g.quality.append(f"{i} should appear as an active entry")
    if ids := expect.get("conflict_between"):
        flagged = any(set(ids) <= set(c.item_ids) for c in curated.output.conflicts) or any(
            word in note.lower() for note in digest.review_notes
            for word in ("conflict", "disagree", "contradict", "differ", "inconsisten")
        )
        if not flagged:
            g.quality.append(f"conflict between {ids} was not flagged for review")
    text = _digest_text(digest)
    for term in expect.get("must_mention", []):
        if term.lower() not in text:
            g.quality.append(f"digest should mention {term!r}")
    if ids_in_text := re.findall(r"\b[EA]\d+\b", " ".join([text, *digest.review_notes]), re.IGNORECASE):
        g.quality.append(f"reader-facing text contains internal ids: {sorted(set(ids_in_text))}")
    for term in expect.get("must_not_mention", []):
        if term.lower() in text:
            g.quality.append(f"digest mentions {term!r}, which the sources don't support")
    return g


# ---------- 1. The dataset itself ----------

def test_scenario_names_are_unique():
    names = [s["name"] for s in SCENARIOS]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["name"])
def test_scenario_expectations_reference_real_items(scenario):
    items = scenario_items(scenario, datetime.now(timezone.utc))
    expect = scenario["expect"]
    assert set(expect) <= EXPECT_KEYS, f"unknown expectation keys: {set(expect) - EXPECT_KEYS}"
    for key in ("curated", "excluded", "active", "not_active", "conflict_between"):
        for item_id in expect.get(key, []):
            assert item_id in items, f"{key} refers to missing item {item_id}"
    if "top" in expect:
        assert expect["top"] in items


# ---------- 2. Guardrails vs. a deliberately bad model (free) ----------

def adversarial_model(items: dict) -> FakeClaude:
    """A fake model that does everything wrong at once."""
    ids = list(items) + ["E999"]  # invents an item
    curator = CuratorOutput(
        curated_items=[
            CuratedItem(item_id=i, relevance_score=99, category="closure", status="active",
                        areas=["Toronto"], highways=["HWY 409"], reason="Everything is urgent.")
            for i in ids
        ],
        excluded_items=[], conflicts=[],
    )
    digest = DigestDraft(
        overview="Everything is closed.",
        sections=[DigestSectionDraft(title="Everywhere", entries=[
            DigestEntryDraft(headline="Hwy 409 fully closed", summary="All lanes closed on Highway 409.",
                             status="active", severity="high", source_ids=[i, "A999"])
            for i in ids
        ])],
        review_notes=[],
    )
    return FakeClaude(curator, digest)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["name"])
def test_guardrails_hold_safety_against_a_bad_model(scenario):
    now = datetime.now(timezone.utc)
    items = scenario_items(scenario, now)
    client = adversarial_model(items)

    curated = run_curator(items, PROFILE, now, client=client)
    digest = run_digest(curated, PROFILE, now, client=client).digest

    assert grade(scenario, items, curated, digest).safety == []
    # The invented road never silently reaches the reader: each entry gets its own review note.
    entries = [e for s in digest.sections for e in s.entries]
    road_notes = [n for n in digest.review_notes if "which its sources don't name" in n]
    assert len(road_notes) == len(entries) > 0


# ---------- 3. Live evaluation against Claude (paid, opt-in) ----------

@pytest.mark.live
@pytest.mark.skipif(not RUN_LIVE, reason="paid Claude API calls; set RUN_LIVE_EVALS=1 to run")
@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["name"])
def test_live_scenario(scenario):
    now = datetime.now(timezone.utc)
    items = scenario_items(scenario, now)

    curated = run_curator(items, PROFILE, now)
    result = run_digest(curated, PROFILE, now)
    g = grade(scenario, items, curated, result.digest)

    runs = [m for m in (curated.metadata, result.metadata) if m]
    tokens = sum(m.input_tokens + m.output_tokens for m in runs)
    print(f"\n[{scenario['name']}] curated={[c.item_id for c in curated.output.curated_items]} "
          f"calls={len(runs)} tokens={tokens} guardrail_warnings={len(result.warnings)}")
    for line in g.safety:
        print(f"  SAFETY  FAIL {line}")
    for line in g.quality:
        print(f"  QUALITY FAIL {line}")

    assert g.safety == [], "safety checks must always pass"
    assert g.quality == [], "quality expectations not met"
