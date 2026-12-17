"""News source 1: CBC Toronto RSS feed.
"""

import httpx

from app.extract.records import ArticleRecord
from app.extract.rss import extract_rss

SOURCE = "cbc_toronto"
FEED_URL = "https://www.cbc.ca/webfeed/rss/rss-canada-toronto"


def extract(client: httpx.Client | None = None, traffic_only: bool = True) -> list[ArticleRecord]:
    return extract_rss(FEED_URL, SOURCE, client, traffic_only)
