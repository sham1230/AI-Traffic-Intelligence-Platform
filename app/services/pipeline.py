"""The end-to-end daily run, and the scheduler that triggers it.
"""

import logging
import smtplib
import time as time_module
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import anthropic

from app import config
from app.agent.llm import AgentError
from app.agent.schemas import EmailContent
from app.database import repository as repo
from app.database.connection import get_session
from app.database.create_tables import create_tables
from app.extract.records import IngestResult
from app.services import process_news1, process_news2, process_news3
from app.services.email import EmailConfigError
from app.services.process_digest import DigestPipelineResult, generate_digest
from app.services.process_email import deliver_digest

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path("output")
SOURCES = (process_news1, process_news2, process_news3)


@dataclass
class RunReport:
    """Everything one run produced, for printing and for the audit record."""

    status: str = "failed"                      # sent | dry_run | failed
    audit_id: int | None = None
    ingest: list[IngestResult] = field(default_factory=list)
    result: DigestPipelineResult | None = None
    email: EmailContent | None = None
    error: str | None = None


# ---------- Steps ----------

def run_ingestion() -> list[IngestResult]:
    """Fetch and store every source. One failing source doesn't stop the others."""
    with get_session() as session:
        return [source.process(session) for source in SOURCES]


def build_and_deliver(send: bool, report: RunReport | None = None) -> RunReport:
    """Build the digest and email, send it (or not), and write an audit record either way."""
    report = report or RunReport()
    started = datetime.now(timezone.utc)
    agent_runs: list = []

    try:
        with get_session() as session:
            report.result = generate_digest(session, now=started)
        agent_runs = list(report.result.runs)
        report.email = deliver_digest(report.result, send=send)
        agent_runs.append(report.email.metadata)
        report.status = "sent" if send else "dry_run"
    except AgentError as exc:
        logger.error("AI step failed: %s", exc)
        report.error, agent_runs = str(exc), exc.runs
    except (anthropic.APIError, EmailConfigError, smtplib.SMTPException) as exc:
        logger.error("Run failed: %s", exc)
        report.error = f"{type(exc).__name__}: {exc}"
    finally:
        report.audit_id = _save_audit(report, started, agent_runs)

    if report.result and report.email:
        _write_outputs(report)
    return report


def run_daily(send: bool = True) -> RunReport:
    """Ingest, then build and deliver. Stops early (and audits it) if every source failed."""
    report = RunReport(ingest=run_ingestion())
    if all(r.error for r in report.ingest):
        report.error = "Every source failed; no digest generated."
        logger.error(report.error)
        report.audit_id = _save_audit(report, datetime.now(timezone.utc), [])
        return report
    return build_and_deliver(send, report)


# ---------- Scheduling ----------

def next_run_at(now: datetime, daily_at: time, tz: ZoneInfo = config.LOCAL_TZ) -> datetime:
    """The next moment the local clock in `tz` reads `daily_at`, returned in UTC.

    Computed in local time so the digest keeps arriving at 6:30 a.m. Toronto
    time across daylight-saving changes.
    """
    local_now = now.astimezone(tz)
    candidate = local_now.replace(hour=daily_at.hour, minute=daily_at.minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate = (candidate + timedelta(days=1)).replace(hour=daily_at.hour, minute=daily_at.minute)
    return candidate.astimezone(timezone.utc)


def run_on_schedule(send: bool = True) -> None:
    """Run forever: sleep until the daily time, run, repeat. Used by the Docker scheduler service."""
    create_tables()  # idempotent; makes a fresh database usable straight away
    daily_at = config.digest_time()
    while True:
        target = next_run_at(datetime.now(timezone.utc), daily_at)
        logger.info("Next digest run at %s (%s %s)", target.isoformat(), daily_at, config.LOCAL_TZ.key)
        time_module.sleep(max(0.0, (target - datetime.now(timezone.utc)).total_seconds()))
        try:
            report = run_daily(send=send)
            logger.info("Scheduled run finished: %s (audit #%s)", report.status, report.audit_id)
        except Exception:
            # Keep the scheduler alive; tomorrow's run should still happen.
            logger.exception("Scheduled run crashed")


# ---------- Helpers ----------

def _save_audit(report: RunReport, started: datetime, agent_runs: list) -> int:
    result = report.result
    with get_session() as session:
        run = repo.save_pipeline_run(
            session,
            started_at=started,
            finished_at=datetime.now(timezone.utc),
            status=report.status,
            article_count=result.article_count if result else 0,
            event_count=result.event_count if result else 0,
            curated_count=result.curated_count if result else 0,
            agent_runs=[r.model_dump(mode="json") for r in agent_runs],
            warnings=result.warnings if result else [],
            review_notes=result.digest.review_notes if result else [],
            digest=result.digest.model_dump(mode="json") if result else None,
            email_subject=report.email.subject if report.email else None,
            error=report.error,
        )
        return run.id


def _write_outputs(report: RunReport) -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)
    (OUTPUT_DIR / "digest_preview.html").write_text(report.email.html, encoding="utf-8")
    (OUTPUT_DIR / "digest.json").write_text(report.result.model_dump_json(indent=2), encoding="utf-8")
