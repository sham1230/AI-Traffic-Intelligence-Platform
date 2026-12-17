"""Ingest news source 3 (Ontario 511) into the traffic_events table.
"""

import httpx
from sqlalchemy.orm import Session

from app.database import repository as repo
from app.extract import news3_scrape
from app.extract.records import IngestResult
from app.services.ingest import ingest


def process(session: Session, client: httpx.Client | None = None) -> IngestResult:
    return ingest(session, news3_scrape, repo.save_traffic_events, client)
