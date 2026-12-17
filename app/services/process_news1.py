"""Ingest news source 1 (CBC Toronto RSS) into the articles table."""

import httpx
from sqlalchemy.orm import Session

from app.database import repository as repo
from app.extract import news1_scrape
from app.extract.records import IngestResult
from app.services.ingest import ingest


def process(session: Session, client: httpx.Client | None = None) -> IngestResult:
    return ingest(session, news1_scrape, repo.save_articles, client)
