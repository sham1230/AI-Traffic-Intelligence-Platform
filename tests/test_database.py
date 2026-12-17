"""Database tests. These run against the Docker Postgres inside a rolled-back transaction."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError

from app.database import repository as repo
from app import config
from app.database.connection import check_connection
from app.extract.records import ArticleRecord, TrafficEventRecord
from app.extract import news3_scrape
from tests.conftest import EVENTS_SAMPLE

NOW = datetime.now(timezone.utc)


def article(external_id="a1", source="cbc_toronto", published_at=NOW, **overrides) -> ArticleRecord:
    return ArticleRecord(**{
        "source": source,
        "external_id": external_id,
        "title": f"Crash on Hwy 401 ({external_id})",
        "url": f"https://example.com/{external_id}",
        "published_at": published_at,
        "content": "Two lanes closed.",
        **overrides,
    })


def event(external_id="e1", last_updated=NOW, **overrides) -> TrafficEventRecord:
    return TrafficEventRecord(**{
        "source": "ontario_511",
        "external_id": external_id,
        "roadway": "HWY 401",
        "direction": "Eastbound",
        "incident_type": "accidentsAndIncidents",
        "incident_subtype": None,
        "severity": "Major",
        "description": "Collision, 2 right lanes closed",
        "lanes_affected": "2 Right Lanes",
        "is_full_closure": False,
        "latitude": 43.64,
        "longitude": -79.65,
        "start_date": NOW - timedelta(hours=1),
        "planned_end_date": None,
        "last_updated": last_updated,
        **overrides,
    })


# ---------- Connectivity ----------

def test_database_url_is_configured():
    assert config.database_url().startswith("postgresql")


def test_database_is_reachable():
    try:
        version = check_connection()
    except OperationalError:
        pytest.skip("PostgreSQL is not running (start it with docker compose)")
    assert "PostgreSQL" in version


# ---------- Articles ----------

def test_save_and_get_articles(db_session):
    assert repo.save_articles(db_session, [article("a1"), article("a2")]) == 2
    titles = {a.title for a in repo.get_articles_since(db_session, NOW - timedelta(hours=1))}
    assert titles == {"Crash on Hwy 401 (a1)", "Crash on Hwy 401 (a2)"}


def test_duplicate_articles_are_skipped(db_session):
    repo.save_articles(db_session, [article("a1")])
    assert repo.save_articles(db_session, [article("a1"), article("a2")]) == 1


def test_same_external_id_from_different_sources_is_not_a_duplicate(db_session):
    assert repo.save_articles(db_session, [article("x", source="cbc_toronto"), article("x", source="citynews_toronto")]) == 2


def test_get_articles_since_excludes_old_and_filters_source(db_session):
    repo.save_articles(
        db_session,
        [
            article("new", source="cbc_toronto"),
            article("old", source="cbc_toronto", published_at=NOW - timedelta(days=3)),
            article("other", source="citynews_toronto"),
        ],
    )
    results = repo.get_articles_since(db_session, NOW - timedelta(hours=1), sources=["cbc_toronto"])
    assert [a.external_id for a in results] == ["new"]


def test_undated_article_uses_created_at(db_session):
    repo.save_articles(db_session, [article("undated", published_at=None)])
    results = repo.get_articles_since(db_session, NOW - timedelta(hours=1))
    assert [a.external_id for a in results] == ["undated"]


def test_article_missing_required_field_is_rejected(db_session):
    # Records refuse a missing title before it ever reaches the database...
    with pytest.raises(ValidationError):
        article("bad", title=None)
    # ...and the database constraint is still there as a second line of defence.
    bad = article("bad").model_copy(update={"title": None})
    with pytest.raises(IntegrityError):
        repo.save_articles(db_session, [bad])


def test_save_empty_lists_is_a_no_op(db_session):
    assert repo.save_articles(db_session, []) == 0
    assert repo.save_traffic_events(db_session, []) == 0


# ---------- Traffic events ----------

def test_save_and_get_traffic_events(db_session):
    assert repo.save_traffic_events(db_session, [event("e1"), event("e2")]) == 2
    events = repo.get_traffic_events_seen_since(db_session, NOW - timedelta(hours=1))
    assert {e.external_id for e in events} == {"e1", "e2"}


def test_traffic_event_is_updated_not_duplicated(db_session):
    repo.save_traffic_events(db_session, [event("e1", lanes_affected="2 Right Lanes")])
    repo.save_traffic_events(db_session, [event("e1", lanes_affected="All lanes open", severity="Minor")])

    events = repo.get_traffic_events_seen_since(db_session, NOW - timedelta(hours=1))
    assert len(events) == 1
    db_session.refresh(events[0])
    assert events[0].lanes_affected == "All lanes open"
    assert events[0].severity == "Minor"


def test_extractor_output_can_be_saved_directly(db_session):
    """The 511 extractor's dicts match the table columns with no conversion."""
    rows = news3_scrape.parse_events(EVENTS_SAMPLE, gta_only=True)
    assert repo.save_traffic_events(db_session, rows) == 1


# ---------- User profile ----------

def test_save_and_get_user_profile(db_session):
    repo.save_user_profile(
        db_session,
        "default",
        preferred_areas=["Toronto", "Milton"],
        preferred_highways=["HWY 401"],
        traffic_interests=["collisions"],
    )
    profile = repo.get_user_profile(db_session, "default")
    assert profile.preferred_areas == ["Toronto", "Milton"]
    assert profile.reporting_style == "concise"  # default applied


def test_save_user_profile_updates_existing(db_session):
    repo.save_user_profile(db_session, "default", preferred_highways=["HWY 401"])
    repo.save_user_profile(db_session, "default", preferred_highways=["QEW"])
    assert repo.get_user_profile(db_session, "default").preferred_highways == ["QEW"]


def test_missing_user_profile_returns_none(db_session):
    assert repo.get_user_profile(db_session, "nobody") is None


def test_events_seen_since_uses_our_refresh_time(db_session):
    from sqlalchemy import update

    from app.database.models import TrafficEvent

    repo.save_traffic_events(db_session, [event("listed"), event("cleared")])
    # Simulate "cleared": 511 stopped listing it, so we last refreshed it two days ago.
    db_session.execute(
        update(TrafficEvent).where(TrafficEvent.external_id == "cleared").values(updated_at=NOW - timedelta(days=2))
    )
    events = repo.get_traffic_events_seen_since(db_session, NOW - timedelta(hours=3))
    assert [e.external_id for e in events] == ["listed"]


# ---------- Audit ----------

def test_save_and_list_pipeline_runs(db_session):
    repo.save_pipeline_run(db_session, started_at=NOW - timedelta(hours=1), finished_at=NOW, status="failed",
                           error="No Anthropic credentials")
    repo.save_pipeline_run(db_session, started_at=NOW, finished_at=NOW, status="sent", article_count=3,
                           agent_runs=[{"agent": "curator", "input_tokens": 10, "output_tokens": 5}],
                           review_notes=["Check the Gardiner"], digest={"overview": "Quiet"},
                           email_subject="GTA traffic")
    runs = repo.get_recent_pipeline_runs(db_session, limit=5)
    assert [r.status for r in runs] == ["sent", "failed"]  # newest first
    assert runs[0].agent_runs[0]["agent"] == "curator"
    assert runs[0].review_notes == ["Check the Gardiner"]
    assert runs[1].error == "No Anthropic credentials"
