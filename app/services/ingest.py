"""The one ingestion routine every source uses: extract, then store.
"""

import logging
from collections.abc import Callable
from types import ModuleType

import httpx
from sqlalchemy.orm import Session

from app.extract.records import IngestResult

logger = logging.getLogger(__name__)

SOURCE_ERRORS = (httpx.HTTPError, ValueError, RuntimeError)


def ingest(session: Session, extractor: ModuleType, save: Callable, client: httpx.Client | None = None) -> IngestResult:
    """Run `extractor.extract()` and store the records with `save(session, records)`."""
    result = IngestResult(source=extractor.SOURCE)
    try:
        records = extractor.extract(client=client)
    except SOURCE_ERRORS as exc:
        logger.error("%s extraction failed: %s", extractor.SOURCE, exc)
        result.error = f"{type(exc).__name__}: {exc}"
        return result

    result.fetched = len(records)
    result.saved = save(session, records)
    logger.info("%s: fetched %d, saved %d", extractor.SOURCE, result.fetched, result.saved)
    return result
