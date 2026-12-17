"""News source 2: CityNews Toronto RSS feed.
"""

import httpx

from app.extract.records import ArticleRecord
from app.extract.rss import extract_rss

SOURCE = "citynews_toronto"
FEED_URL = "https://toronto.citynews.ca/feed/"


def extract(client: httpx.Client | None = None, traffic_only: bool = True) -> list[ArticleRecord]:
    return extract_rss(FEED_URL, SOURCE, client, traffic_only)
