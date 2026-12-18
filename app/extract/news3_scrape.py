"""News source 3: Ontario 511 traffic events API (structured, verified data).
"""

import logging
from contextlib import nullcontext
from datetime import datetime, timezone

import httpx

from app import config
from app.extract.records import TrafficEventRecord

logger = logging.getLogger(__name__)

SOURCE = "ontario_511"
EVENTS_URL = "https://511on.ca/api/v2/get/event"


def _epoch_to_dt(value) -> datetime | None:
    if value in (None, "", 0):
        return None
    return datetime.fromtimestamp(int(value), tz=timezone.utc)


def in_gta(lat, lon) -> bool:
    if lat is None or lon is None:
        return False
    b = config.GTA_BBOX
    return b["min_lat"] <= lat <= b["max_lat"] and b["min_lon"] <= lon <= b["max_lon"]


def normalize_event(raw: dict) -> TrafficEventRecord:
    """Map 511's field names to our record."""
    return TrafficEventRecord(
        source=SOURCE,
        external_id=str(raw["ID"]),
        roadway=raw.get("RoadwayName"),
        direction=raw.get("DirectionOfTravel"),
        incident_type=raw.get("EventType"),
        incident_subtype=raw.get("EventSubType"),
        severity=raw.get("Severity"),
        description=raw.get("Description"),
        lanes_affected=raw.get("LanesAffected"),
        is_full_closure=raw.get("IsFullClosure"),
        latitude=raw.get("Latitude"),
        longitude=raw.get("Longitude"),
        start_date=_epoch_to_dt(raw.get("StartDate")),
        planned_end_date=_epoch_to_dt(raw.get("PlannedEndDate")),
        last_updated=_epoch_to_dt(raw.get("LastUpdated")),
    )


def parse_events(payload: list[dict], gta_only: bool = True) -> list[TrafficEventRecord]:
    if not isinstance(payload, list):
        raise ValueError(f"{SOURCE}: expected a JSON list of events, got {type(payload).__name__}")

    events = []
    for raw in payload:
        if "ID" not in raw:
            logger.warning("%s: skipping event without ID", SOURCE)
            continue
        if gta_only and not in_gta(raw.get("Latitude"), raw.get("Longitude")):
            continue
        events.append(normalize_event(raw))
    logger.info("%s: %d of %d events kept", SOURCE, len(events), len(payload))
    return events


def fetch_events(client: httpx.Client | None = None) -> list[dict]:
    api_key = config.ontario_511_api_key()
    if not api_key:
        raise RuntimeError("ONTARIO_511_API_KEY is not set. Request a key at https://511on.ca/developers/doc")

    with nullcontext(client) if client else httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS) as http:
        response = http.get(EVENTS_URL, params={"key": api_key, "format": "json", "lang": "en"})
    if response.is_error:  # an invalid key comes back as HTTP 400
        # Not raise_for_status(): its message includes the request URL, and the key is in the URL.
        raise RuntimeError(f"Ontario 511 API returned HTTP {response.status_code}")
    return response.json()


def extract(client: httpx.Client | None = None, gta_only: bool = True) -> list[TrafficEventRecord]:
    return parse_events(fetch_events(client), gta_only)
