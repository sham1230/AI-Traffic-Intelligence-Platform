"""Agent and orchestration tests
"""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from app import config
from app.agent import prompts
from app.agent.context import build_items, local
from app.agent.curator_agent import run_curator
from app.agent.digest_agent import run_digest
from app.agent.email_agent import run_email
from app.agent.guardrails import road_mentions, supports_active
from app.agent.llm import AgentError
from app.agent.schemas import Conflict, CuratedItem, CuratorOutput, ExcludedItem
from app.profiles.user_profile import UserProfile
from app.services.process_email import render_email
from tests.conftest import (
    NOW, FakeClaude, curated_item, digest_draft, email_draft, entry, make_article, make_event,
)

PROFILE = UserProfile(display_name="Sam")


def curate(items, curated, conflicts=()):
    """Run the Curator with a fake model that returns `curated`."""
    output = CuratorOutput(curated_items=curated, excluded_items=[], conflicts=list(conflicts))
    return run_curator(items, PROFILE, NOW, client=FakeClaude(output))


def digest_for(items, curated_ids, draft, conflicts=()):
    """Curate `curated_ids`, then run the Digest Agent with a fake model returning `draft`."""
    curated = curate(items, [curated_item(i) for i in curated_ids], conflicts)
    return run_digest(curated, PROFILE, NOW, client=FakeClaude(draft))


# ---------- Context building ----------

def test_items_get_ids_and_timing_computed_in_python():
    items = build_items([make_event(1, planned_end_date=NOW - timedelta(hours=1)), make_event(2, last_updated=None)],
                        [make_article(7, content="x" * 5000)], NOW)
    assert set(items) == {"E1", "E2", "A7"}
    assert (items["E1"].hours_since_update, items["E1"].planned_end_passed) == (0.5, True)
    assert items["E1"].last_updated.isoformat() == "2026-12-15T11:30:00-05:00"  # Toronto local, not UTC
    assert (items["E2"].hours_since_update, items["E2"].planned_end_passed) == (None, None)  # unknown stays unknown
    assert items["A7"].hours_since_published == 1.0
    assert items["A7"].content.endswith("[truncated]")
    assert len(items["A7"].content) < config.ARTICLE_CONTENT_CHAR_LIMIT + 20


# ---------- Curator ----------

def test_curator_request_and_audit_record():
    items = build_items([make_event(1)], [make_article(2)], NOW)
    client = FakeClaude(CuratorOutput(curated_items=[curated_item("E1")],
                                      excluded_items=[ExcludedItem(item_id="A2", reason="dup")], conflicts=[]))
    result = run_curator(items, PROFILE, NOW, client=client)

    call = client.calls[0]
    assert call["system"] == prompts.CURATOR_SYSTEM_PROMPT and call["model"] == config.CLAUDE_MODEL
    assert call["output_config"]["effort"] == config.AGENT_EFFORT["curator"]
    assert call["output_config"]["format"]["schema"]["title"] == "CuratorOutput"  # schema built from the Pydantic model
    assert ("fallbacks" in call) is config.CLAUDE_USE_REFUSAL_FALLBACK  # never sent to Haiku
    assert all(s in client.last_user_message for s in (local(NOW).isoformat(), '"Mississauga"', '"E1"', '"A2"'))
    assert (result.metadata.prompt_version, result.metadata.request_id) == (prompts.CURATOR_PROMPT_VERSION, "req_test_123")


def test_curator_output_is_grounded_ranked_and_complete():
    items = build_items([make_event(1), make_event(2), make_event(3), make_event(4)], [], NOW)
    result = curate(items, [curated_item("E1", 3), curated_item("E2", 42), curated_item("E3", 7),
                            curated_item("E1", 9), curated_item("E999")],
                    conflicts=[Conflict(item_ids=["E1", "Z9"], description="x")])
    assert [(c.item_id, c.relevance_score) for c in result.output.curated_items] == [("E2", 10), ("E3", 7), ("E1", 3)]
    assert result.output.conflicts[0].item_ids == ["E1"]                   # unknown id removed from conflict
    assert any("E999" in w for w in result.warnings)                       # invented id dropped
    assert any("did not account for: E4" in w for w in result.warnings)    # forgotten item reported


def test_agents_skip_the_api_when_there_is_nothing_to_do():
    client = FakeClaude()
    curated = run_curator({}, PROFILE, NOW, client=client)
    assert run_digest(curated, PROFILE, NOW, client=client).digest.sections == []
    assert client.calls == []


@pytest.mark.parametrize("output,stop_reason,message", [
    (CuratorOutput(curated_items=[], excluded_items=[], conflicts=[]), "refusal", "refused"),
    (CuratorOutput(curated_items=[], excluded_items=[], conflicts=[]), "max_tokens", "max_tokens"),
    (None, "end_turn", "no structured output"),
    ('{"curated_items": [{"item_', "end_turn", "did not match the CuratorOutput schema"),
    (TypeError("Could not resolve authentication method"), "end_turn", "No Anthropic credentials"),
])
def test_unusable_responses_raise(output, stop_reason, message):
    items = build_items([make_event(1)], [], NOW)
    with pytest.raises(AgentError, match=message):
        run_curator(items, PROFILE, NOW, client=FakeClaude(output, stop_reason=stop_reason))


def test_schema_rejects_values_outside_the_allowed_set():
    with pytest.raises(ValidationError):
        CuratedItem(item_id="E1", relevance_score=5, category="collision", status="ongoing",
                    areas=[], highways=[], reason="x")


# ---------- Digest ----------

def test_digest_sees_only_curated_items_with_curator_notes():
    items = build_items([make_event(1)], [make_article(2, title="Library opens")], NOW)
    client = FakeClaude(digest_draft(entry(["E1"])))
    run_digest(curate(items, [curated_item("E1")]), PROFILE, NOW, client=client)
    assert '"E1"' in client.last_user_message and '"curator"' in client.last_user_message
    assert "Library opens" not in client.last_user_message


@pytest.mark.parametrize("ids,verified,urls", [
    (["E1", "A2"], True, ["https://511on.ca/", "https://toronto.citynews.ca/story-2"]),
    (["A2"], False, ["https://toronto.citynews.ca/story-2"]),
])
def test_digest_sources_and_verified_come_from_input(ids, verified, urls):
    items = build_items([make_event(1)], [make_article(2)], NOW)
    e = digest_for(items, ids, digest_draft(entry(ids))).digest.sections[0].entries[0]
    assert e.verified is verified and [s.url for s in e.sources] == urls


def test_digest_drops_unsupported_entries_and_unknown_ids():
    items = build_items([make_event(1)], [make_article(2)], NOW)
    result = digest_for(items, ["E1"], digest_draft(entry(["E1", "E77"]), entry(["A2"], headline="Made-up")))
    assert [(e.headline, e.source_ids) for e in result.digest.sections[0].entries] == [("Lanes closed on Hwy 401 EB", ["E1"])]
    assert any("E77" in w for w in result.warnings) and any("Made-up" in w for w in result.warnings)


def test_curator_conflicts_always_reach_review_notes():
    items = build_items([make_event(1)], [make_article(2)], NOW)
    result = digest_for(items, ["E1", "A2"], digest_draft(entry(["E1"]), notes=["Check E1 before travel."]),
                        conflicts=[Conflict(item_ids=["E1", "A2"], description="closed vs reopened")])
    assert any("closed vs reopened" in n for n in result.digest.review_notes)
    assert "Check the Ontario 511 report on HWY 401 Eastbound before travel." in result.digest.review_notes


# ---------- Governance guardrails ----------

def test_road_mentions_and_active_support_rules():
    assert road_mentions("Hwy 401 near the QEW and Highway 7") == {"401", "QEW", "7"}
    assert road_mentions("Don Valley Parkway, the Gardiner, $4010") == {"DVP", "Gardiner"}
    items = build_items([make_event(1), make_event(2, planned_end_date=NOW - timedelta(hours=1))],
                        [make_article(3), make_article(4, published_at=NOW - timedelta(hours=10))], NOW)
    assert [supports_active(items[i]) for i in ("E1", "E2", "A3", "A4")] == [True, False, True, False]


def test_stale_items_cannot_be_presented_as_active():
    items = build_items([make_event(1, planned_end_date=NOW - timedelta(hours=2))],
                        [make_article(2, published_at=NOW - timedelta(hours=20))], NOW)
    assert curate(items, [curated_item("A2")]).output.curated_items[0].status == "unclear"
    digest = digest_for(items, ["E1"], digest_draft(entry(["E1"], status="active"))).digest
    assert digest.sections[0].entries[0].status == "unclear"
    assert any("don't confirm this is still happening" in n for n in digest.review_notes)


def test_unsupported_road_is_flagged_but_kept():
    items = build_items([make_event(1)], [], NOW)  # the source is about HWY 401 only
    digest = digest_for(items, ["E1"], digest_draft(entry(["E1"]), entry(["E1"], headline="Hwy 401 and QEW"))).digest
    assert len(digest.sections[0].entries) == 2
    assert [n for n in digest.review_notes if "which its sources don't name" in n] == [
        "\"Hwy 401 and QEW\" mentions QEW, which its sources don't name. Please check before relying on it."]


# ---------- Email ----------

def test_email_agent_writes_framing_without_seeing_urls():
    digest = digest_for(build_items([make_event(1)], [make_article(2)], NOW), ["E1", "A2"], digest_draft(entry(["E1", "A2"]))).digest
    client = FakeClaude(email_draft())
    framing = run_email(digest, PROFILE, client=client)
    assert framing.draft.subject == "GTA traffic: Hwy 401 EB lanes closed"
    assert framing.metadata.prompt_version == prompts.EMAIL_PROMPT_VERSION
    assert "citynews.ca" not in client.last_user_message and "Lanes closed on Hwy 401 EB" in client.last_user_message


def test_email_renders_digest_verbatim_and_escapes_html():
    items = build_items([make_event(1)], [make_article(2)], NOW)
    digest = digest_for(items, ["E1", "A2"], digest_draft(entry(["E1", "A2"]), entry(["E1"], headline="<script>x</script>"),
                                                          notes=["Check the timing"])).digest
    html, text = render_email(digest, email_draft())
    for expected in ("Hi Sam,", "Lanes closed on Hwy 401 EB", "Two right lanes closed.",
                     "https://toronto.citynews.ca/story-2", "Verified by Ontario 511", "Check the timing"):
        assert expected in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "HIGHWAY 401" in text and "<script>x</script>" in text  # plain text isn't HTML, so no escaping


def test_every_prompt_carries_the_ground_rules():
    for prompt in (prompts.CURATOR_SYSTEM_PROMPT, prompts.DIGEST_SYSTEM_PROMPT, prompts.EMAIL_SYSTEM_PROMPT):
        assert prompt.startswith(prompts.GROUND_RULES) and "Never describe an incident as active" in prompt

