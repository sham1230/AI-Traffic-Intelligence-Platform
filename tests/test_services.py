"""Service-layer tests: ingestion, the digest pipeline and email delivery.
"""

import httpx
import pytest

from app.agent import prompts
from app.agent.llm import AgentError
from app.agent.schemas import CuratorOutput
from app.extract.records import IngestResult
from app.services import email as email_service
from app.services import process_news1, process_news3
from app.services.process_digest import generate_digest
from app.services.process_email import deliver_digest
from tests.conftest import FakeClaude, FakeSMTP, curated_item, digest_draft, email_draft, entry, make_client, seed_db


# ---------- Ingestion (process_news1/2/3) ----------
def test_ingest_service_saves_and_skips_repeats(rss_client, db_session):
    first = process_news1.process(db_session, client=rss_client)
    second = process_news1.process(db_session, client=rss_client)
    assert first == IngestResult(source="cbc_toronto", fetched=1, saved=1)
    assert second.saved == 0


def test_ingest_service_reports_source_failure_without_raising(db_session):
    client = make_client(lambda request: httpx.Response(503))
    result = process_news1.process(db_session, client=client)
    assert result.saved == 0 and "HTTPStatusError" in result.error


def test_511_service_reports_missing_key_without_raising(db_session, monkeypatch):
    monkeypatch.delenv("ONTARIO_511_API_KEY", raising=False)
    result = process_news3.process(db_session)
    assert "ONTARIO_511_API_KEY" in result.error


def test_511_service_saves_gta_events(events_client, fake_511_key, db_session):
    result = process_news3.process(db_session, client=events_client)
    assert (result.fetched, result.saved, result.error) == (1, 1, None)


# ---------- Digest pipeline and email (process_digest / process_email) ----------
def pipeline(ids):
    curator = CuratorOutput(curated_items=[curated_item(i) for i in ids], excluded_items=[], conflicts=[])
    return FakeClaude(curator, digest_draft(entry(ids)), email_draft())


@pytest.mark.parametrize("with_event", [True, False])
def test_generate_digest_runs_curator_then_digest(db_session, with_event):
    now, ids = seed_db(db_session, with_event)
    client = pipeline(ids)
    result = generate_digest(db_session, now=now, client=client)
    assert [c["system"] for c in client.calls] == [prompts.CURATOR_SYSTEM_PROMPT, prompts.DIGEST_SYSTEM_PROMPT]
    assert [r.agent for r in result.runs] == ["curator", "digest"]
    assert result.digest.sections[0].entries[0].verified is with_event
    assert any("No current Ontario 511" in n for n in result.digest.review_notes) is not with_event


def test_failed_run_keeps_audit_records_of_every_call(db_session):
    now, ids = seed_db(db_session)
    client = FakeClaude(CuratorOutput(curated_items=[curated_item(i) for i in ids], excluded_items=[], conflicts=[]), None)
    with pytest.raises(AgentError) as exc_info:
        generate_digest(db_session, now=now, client=client)
    assert [r.agent for r in exc_info.value.runs] == ["curator", "digest"]


@pytest.mark.parametrize("send", [True, False])
def test_deliver_digest_sends_only_when_asked(db_session, monkeypatch, send):
    now, ids = seed_db(db_session)
    client = pipeline(ids)
    result = generate_digest(db_session, now=now, client=client)
    monkeypatch.setenv("GMAIL_ADDRESS", "me@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "app-password")
    monkeypatch.delenv("EMAIL_RECIPIENT", raising=False)
    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent = []

    deliver_digest(result, send=send, client=client)
    assert len(FakeSMTP.sent) == int(send)
    if send:
        msg = FakeSMTP.sent[0]
        assert (msg["To"], msg["Subject"]) == ("me@example.com", "GTA traffic: Hwy 401 EB lanes closed")
        assert [p.get_content_type() for p in msg.iter_parts()] == ["text/plain", "text/html"]


def test_send_email_requires_gmail_config(monkeypatch):
    monkeypatch.delenv("GMAIL_ADDRESS", raising=False)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    with pytest.raises(email_service.EmailConfigError):
        email_service.send_email("s", "<p>h</p>", "t")


# ---------- Scheduling ----------

from datetime import datetime, time, timezone

from app.services.pipeline import next_run_at


@pytest.mark.parametrize("now_utc,expected_utc", [
    # 06:00 Toronto (EST, UTC-5) -> later today at 06:30 Toronto
    (datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc), datetime(2026, 12, 15, 11, 30, tzinfo=timezone.utc)),
    # 07:00 Toronto -> already past, so tomorrow 06:30
    (datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc), datetime(2026, 12, 16, 11, 30, tzinfo=timezone.utc)),
    # Exactly 06:30 -> tomorrow, so one moment never triggers twice
    (datetime(2026, 12, 15, 11, 30, tzinfo=timezone.utc), datetime(2026, 12, 16, 11, 30, tzinfo=timezone.utc)),
    # Daylight saving starts 8 Mar 2026: 06:30 Toronto is then EDT (UTC-4)
    (datetime(2026, 3, 7, 12, 0, tzinfo=timezone.utc), datetime(2026, 3, 8, 10, 30, tzinfo=timezone.utc)),
])
def test_next_run_follows_toronto_local_time(now_utc, expected_utc):
    assert next_run_at(now_utc, time(6, 30)) == expected_utc
