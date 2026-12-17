"""Shared fixtures. External HTTP is always mocked with httpx.MockTransport,"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.agent.schemas import (
    CuratedItem, DigestDraft, DigestEntryDraft, DigestSectionDraft, EmailDraft,
)
from app.database.models import Article, TrafficEvent
from app.database import repository as repo
from app.extract.records import ArticleRecord, TrafficEventRecord

RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
  <title>Sample Toronto News</title>
  <item>
    <title>Multi-vehicle collision closes Hwy 401 eastbound lanes near Mississauga</title>
    <link>https://example.com/401-crash</link>
    <guid>story-1</guid>
    <pubDate>Tue, 15 Dec 2026 07:30:00 EST</pubDate>
    <description><![CDATA[<p>Police say three vehicles were involved.</p>]]></description>
    <content:encoded><![CDATA[<p>Police say three vehicles were involved &amp; two lanes remain closed.</p>]]></content:encoded>
  </item>
  <item>
    <title>Toronto library unveils new reading program</title>
    <link>https://example.com/library</link>
    <pubDate>Tue, 15 Dec 2026 09:00:00 EST</pubDate>
    <description>Nothing to do with roads.</description>
  </item>
  <item>
    <title>Item with no link is dropped</title>
    <description>traffic traffic traffic</description>
  </item>
</channel>
</rss>"""

EVENTS_SAMPLE = [
    {   # Inside the GTA (Hwy 401 near Mississauga)
        "ID": 1001, "RoadwayName": "HWY 401", "DirectionOfTravel": "Eastbound",
        "Description": "Collision, 2 right lanes closed", "EventType": "accidentsAndIncidents",
        "EventSubType": None, "Severity": "Major", "LanesAffected": "2 Right Lanes",
        "IsFullClosure": False, "Latitude": 43.64, "Longitude": -79.65,
        "StartDate": 1797337800, "PlannedEndDate": None, "LastUpdated": 1797339600,
    },
    {   # Ottawa — outside the GTA box
        "ID": 1002, "RoadwayName": "HWY 417", "DirectionOfTravel": "Westbound",
        "Description": "Roadwork", "EventType": "roadwork", "Severity": "Minor",
        "Latitude": 45.42, "Longitude": -75.69, "LastUpdated": 1797339600,
    },
    {   # Missing coordinates — cannot be placed, dropped when filtering to GTA
        "ID": 1003, "RoadwayName": "HWY 403", "EventType": "closures",
        "Latitude": None, "Longitude": None,
    },
]


def make_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def rss_client():
    return make_client(lambda request: httpx.Response(200, content=RSS_SAMPLE))


@pytest.fixture
def events_client():
    return make_client(lambda request: httpx.Response(200, content=json.dumps(EVENTS_SAMPLE)))


@pytest.fixture
def fake_511_key(monkeypatch):
    monkeypatch.setenv("ONTARIO_511_API_KEY", "test-key")


# ---------- Database ----------

@pytest.fixture(scope="session")
def db_engine():
    """A separate test database on the Docker Postgres (<dev db name>_test).

    Keeping tests out of the dev database means live data there can't affect
    results. The test database is created on first use. Tests that need it
    are skipped if Postgres isn't running.
    """
    from sqlalchemy import create_engine, make_url, text
    from sqlalchemy.exc import OperationalError

    from app import config
    from app.database.models import Base

    dev_url = make_url(config.database_url())
    test_url = dev_url.set(database=f"{dev_url.database}_test")

    try:
        admin = create_engine(dev_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": test_url.database})
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{test_url.database}"'))
        admin.dispose()
    except OperationalError:
        pytest.skip("PostgreSQL is not running (start it with docker compose)")

    engine = create_engine(test_url)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(db_engine):
    """A session inside a transaction that is always rolled back.

    The repository's own commits become savepoints, so each test sees its own
    writes but nothing it does is left behind in the database.
    """
    from sqlalchemy.orm import Session

    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


# ---------- Claude ----------

class FakeClaude:
    """Stands in for anthropic.Anthropic's streaming call. Each queued output is
    returned as the answer's text: a Pydantic model becomes its JSON, a string is
    sent as-is (e.g. broken JSON), None means no text at all, and an exception is
    raised as if the SDK raised it. Every request is recorded so tests can check
    what the agent sent."""

    def __init__(self, *outputs, stop_reason="end_turn"):
        self._outputs = list(outputs)
        self._stop_reason = stop_reason
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        output = self._outputs.pop(0) if self._outputs else None
        if isinstance(output, Exception):
            raise output
        text = output.model_dump_json() if hasattr(output, "model_dump_json") else output
        content = [SimpleNamespace(type="thinking", thinking="")]  # answers may start with thinking
        if text is not None:
            content.append(SimpleNamespace(type="text", text=text))
        message = SimpleNamespace(
            content=content,
            stop_reason=self._stop_reason,
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=1234, output_tokens=321),
            _request_id="req_test_123",
        )
        return _FakeStream(message)

    @property
    def last_user_message(self) -> str:
        return self.calls[-1]["messages"][0]["content"]


class _FakeStream:
    def __init__(self, message):
        self._message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._message


# ---------- Builders for agent tests ----------
# Small factories with sensible defaults; each test overrides only what it checks.

NOW = datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)


def make_event(id=1, **kw) -> TrafficEvent:
    """An unsaved 511 event row: a fresh 401 collision unless overridden."""
    return TrafficEvent(**{
        "id": id, "source": "ontario_511", "external_id": f"ev{id}", "roadway": "HWY 401",
        "direction": "Eastbound", "incident_type": "accidentsAndIncidents", "incident_subtype": None,
        "severity": "Major", "description": "Collision, 2 right lanes closed", "lanes_affected": "2 Right Lanes",
        "is_full_closure": False, "latitude": 43.64, "longitude": -79.65,
        "start_date": NOW - timedelta(hours=2), "planned_end_date": None,
        "last_updated": NOW - timedelta(minutes=30), **kw,
    })


def make_article(id=1, **kw) -> Article:
    """An unsaved article row: a 1-hour-old 401 crash story unless overridden."""
    return Article(**{
        "id": id, "source": "citynews_toronto", "external_id": f"art{id}",
        "title": "Crash closes lanes on Hwy 401 near Mississauga", "url": f"https://toronto.citynews.ca/story-{id}",
        "published_at": NOW - timedelta(hours=1), "content": "Police say two lanes are closed.", **kw,
    })


def curated_item(item_id, score=8, status="active") -> CuratedItem:
    return CuratedItem(item_id=item_id, relevance_score=score, category="collision", status=status,
                       areas=["Mississauga"], highways=["HWY 401"], reason="On the reader's route.")


def entry(source_ids, headline="Lanes closed on Hwy 401 EB", status="active") -> DigestEntryDraft:
    return DigestEntryDraft(headline=headline, summary="Two right lanes closed.", status=status,
                            severity="high", source_ids=source_ids)


def digest_draft(*entries, notes=()) -> DigestDraft:
    return DigestDraft(overview="Busy morning on the 401.", review_notes=list(notes),
                       sections=[DigestSectionDraft(title="Highway 401", entries=list(entries))])


def email_draft() -> EmailDraft:
    return EmailDraft(subject="GTA traffic: Hwy 401 EB lanes closed", greeting="Hi Sam,",
                      intro="The 401 is the one to watch today.", sign_off="Drive safe!")


def seed_db(session, with_event=True) -> tuple[datetime, list[str]]:
    """Store one fresh article (and optionally one 511 event); return (now, their item ids)."""
    now = datetime.now(timezone.utc)
    repo.save_articles(session, [ArticleRecord(
        source="citynews_toronto", external_id="s1", title="Crash on Hwy 401",
        url="https://toronto.citynews.ca/s1", published_at=now - timedelta(hours=1), content="Lanes closed.")])
    if with_event:
        repo.save_traffic_events(session, [TrafficEventRecord(
            source="ontario_511", external_id="ev1", roadway="HWY 401", direction="Eastbound",
            incident_type="accidentsAndIncidents", severity="Major", description="Collision",
            last_updated=now - timedelta(minutes=20))])
    ids = [f"A{a.id}" for a in repo.get_articles_since(session, now - timedelta(days=1))]
    ids += [f"E{e.id}" for e in repo.get_traffic_events_seen_since(session, now - timedelta(hours=1))]
    return now, ids


class FakeSMTP:
    """Stands in for smtplib.SMTP_SSL and keeps the messages it was asked to send."""

    sent: list = []

    def __init__(self, host, port, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)
