from datetime import datetime, timezone

import httpx
import pytest

from app.extract.rss import clean_html, is_traffic_related, parse_articles
from app.extract import news1_scrape, news2_scrape, news3_scrape
from tests.conftest import EVENTS_SAMPLE, make_client


# ---------- RSS (news1 / news2) ----------

def test_rss_keeps_only_traffic_articles(rss_client):
    articles = news1_scrape.extract(client=rss_client)
    assert [a.title for a in articles] == [
        "Multi-vehicle collision closes Hwy 401 eastbound lanes near Mississauga"
    ]


def test_rss_article_fields_preserve_source_metadata(rss_client):
    article = news2_scrape.extract(client=rss_client)[0]
    assert article.source == "citynews_toronto"
    assert article.url == "https://example.com/401-crash"
    assert article.external_id == "story-1"
    # 07:30 EST == 12:30 UTC
    assert article.published_at == datetime(2026, 12, 15, 12, 30, tzinfo=timezone.utc)
    # Prefers <content:encoded> and strips HTML/entities
    assert article.content == "Police say three vehicles were involved & two lanes remain closed."


def test_rss_without_filter_still_drops_items_missing_link(rss_client):
    articles = news1_scrape.extract(client=rss_client, traffic_only=False)
    assert len(articles) == 2


def test_rss_http_error_is_raised():
    client = make_client(lambda request: httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        news1_scrape.extract(client=client)


def test_rss_garbage_is_rejected():
    with pytest.raises(ValueError):
        parse_articles(b"this is not xml", "test")


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Crash on the Gardiner", True),
        ("Delays on Hwy 401 westbound", True),
        ("Lanes reopen after collision", True),
        ("Condo sells for $4000 per square foot", False),
        ("Raptors win in overtime", False),
    ],
)
def test_traffic_keyword_filter(text, expected):
    assert is_traffic_related(text) is expected


def test_clean_html():
    assert clean_html("<p>A &amp; B</p>\n<br/>C") == "A & B C"
    assert clean_html(None) == ""


# ---------- Ontario 511 (news3) ----------

def test_511_keeps_only_gta_events(events_client, fake_511_key):
    events = news3_scrape.extract(client=events_client)
    assert [e.external_id for e in events] == ["1001"]


def test_511_event_is_normalized(events_client, fake_511_key):
    event = news3_scrape.extract(client=events_client)[0]
    assert event.roadway == "HWY 401"
    assert event.direction == "Eastbound"
    assert event.incident_type == "accidentsAndIncidents"
    assert event.severity == "Major"
    assert event.last_updated == datetime.fromtimestamp(1797339600, tz=timezone.utc)
    assert event.planned_end_date is None  # missing stays missing, never invented


def test_511_sends_key_and_format(fake_511_key):
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, json=[])

    news3_scrape.extract(client=make_client(handler))
    assert seen == {"key": "test-key", "format": "json", "lang": "en"}


def test_511_missing_key_raises(monkeypatch):
    monkeypatch.delenv("ONTARIO_511_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ONTARIO_511_API_KEY"):
        news3_scrape.fetch_events()


def test_511_invalid_key_raises(fake_511_key):
    client = make_client(lambda r: httpx.Response(400, text="<Error><Message>Invalid Key</Message></Error>"))
    with pytest.raises(RuntimeError, match="HTTP 400") as exc:
        news3_scrape.extract(client=client)
    assert "key=" not in str(exc.value)


def test_511_unexpected_payload_raises():
    with pytest.raises(ValueError):
        news3_scrape.parse_events({"error": "nope"})


def test_511_event_without_id_is_skipped():
    assert news3_scrape.parse_events([{"RoadwayName": "HWY 401"}], gta_only=False) == []


def test_511_without_gta_filter_keeps_all():
    assert len(news3_scrape.parse_events(EVENTS_SAMPLE, gta_only=False)) == 3

