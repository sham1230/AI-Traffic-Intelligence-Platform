"""Shared RSS helpers used by news1 (CBC Toronto) and news2 (CityNews Toronto).
"""

import calendar
import html
import logging
import re
from contextlib import nullcontext
from datetime import datetime, timezone

import feedparser
import httpx

from app import config
from app.extract.records import ArticleRecord

logger = logging.getLogger(__name__)

# Deliberately simple keyword filter (spec: keep filtering simple for v1).
# Word keywords match as prefixes ("crash" -> "crashed", "lane" -> "lanes");
# highway numbers must match exactly so "4000" does not count as "400".
TRAFFIC_WORDS = [
    "traffic", "collision", "crash", "accident", "highway", "hwy", "expressway",
    "road closure", "closure", "lane", "construction", "detour", "gridlock",
    "congestion", "commut", "pedestrian", "cyclist", "struck", "driver",
    "vehicle", "transit", "ttc", "go transit", "metrolinx", "subway",
    "streetcar", "gardiner", "dvp", "don valley parkway", "qew",
]
_KEYWORD_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in TRAFFIC_WORDS) + r")\w*"
    r"|\b(?:" + "|".join(config.GTA_HIGHWAY_NUMBERS) + r")\b",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean_html(raw: str | None) -> str:
    """Strip tags and entities from RSS HTML snippets to get plain text."""
    if not raw:
        return ""
    return _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", raw))).strip()


def is_traffic_related(*texts: str) -> bool:
    return any(_KEYWORD_RE.search(t or "") for t in texts)


def _published_at(entry) -> datetime | None:
    # feedparser normalises dates to a UTC time.struct_time; timegm keeps it UTC.
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)


def _content(entry) -> str:
    # Prefer full content (<content:encoded>) when the feed provides it,
    # otherwise fall back to the summary/description.
    if entry.get("content"):
        return clean_html(entry["content"][0].get("value"))
    return clean_html(entry.get("summary"))


def fetch_feed(url: str, client: httpx.Client | None = None) -> bytes:
    """Download a feed. Raises httpx.HTTPError on network or HTTP failure."""
    # Use the caller's client (tests pass a mock) or open and close our own.
    with nullcontext(client) if client else httpx.Client(
        timeout=config.HTTP_TIMEOUT_SECONDS, headers={"User-Agent": config.HTTP_USER_AGENT}, follow_redirects=True
    ) as http:
        response = http.get(url)
    response.raise_for_status()
    return response.content


def parse_articles(feed_bytes: bytes, source: str, traffic_only: bool = True) -> list[ArticleRecord]:
    """Turn raw RSS bytes into articles, optionally keeping only traffic-related items."""
    feed = feedparser.parse(feed_bytes)
    if feed.bozo and not feed.entries:
        raise ValueError(f"{source}: feed could not be parsed ({feed.bozo_exception})")

    articles = []
    for entry in feed.entries:
        title = clean_html(entry.get("title"))
        url = entry.get("link")
        if not title or not url:
            continue  # unusable without a title and a source link
        content = _content(entry)
        if traffic_only and not is_traffic_related(title, content):
            continue
        articles.append(ArticleRecord(
            source=source,
            external_id=entry.get("id") or url,
            title=title,
            url=url,
            published_at=_published_at(entry),
            content=content,
        ))
    logger.info("%s: %d of %d entries kept", source, len(articles), len(feed.entries))
    return articles


def extract_rss(url: str, source: str, client: httpx.Client | None = None,
                traffic_only: bool = True) -> list[ArticleRecord]:
    return parse_articles(fetch_feed(url, client), source, traffic_only)
