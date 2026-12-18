"""Command-line entry point. Parses a command, calls the pipeline, prints the result.
"""

import argparse
import logging
import sys

from app.database import repository as repo
from app.database.connection import check_connection, get_session
from app.database.create_tables import create_tables
from app.extract.records import IngestResult
from app.services import pipeline

COMMANDS = ["check-db", "create-tables", "ingest", "preview", "run", "schedule", "audit"]


def print_ingest(results: list[IngestResult]) -> None:
    for r in results:
        status = f"ERROR {r.error}" if r.error else f"fetched {r.fetched}, saved {r.saved}"
        print(f"  {r.source:<18} {status}")


def print_report(report: pipeline.RunReport) -> int:
    print_ingest(report.ingest)
    if report.result and report.email:
        result = report.result
        print(f"\n  Inputs: {result.article_count} articles, {result.event_count} current 511 events")
        print(f"  Curated: {result.curated_count} items in {len(result.digest.sections)} sections")
        for run in result.runs + [report.email.metadata]:
            print(f"  {run.agent:<8} {run.model}  {run.prompt_version}  in={run.input_tokens} out={run.output_tokens}")
        for warning in result.warnings:
            print(f"  warning: {warning}")
        print(f"\n  Subject: {report.email.subject}")
        print(f"  Preview: {pipeline.OUTPUT_DIR / 'digest_preview.html'}")
    print(f"  Audit record #{report.audit_id}: {report.status}")
    return 0 if report.status != "failed" else 1


def print_audit(limit: int = 10) -> None:
    with get_session() as session:
        runs = repo.get_recent_pipeline_runs(session, limit)
    if not runs:
        print("  No runs recorded yet.")
    for r in runs:
        tokens = sum(a["input_tokens"] + a["output_tokens"] for a in r.agent_runs)
        print(f"  #{r.id:<4} {r.started_at:%Y-%m-%d %H:%M} UTC  {r.status:<8} "
              f"in: {r.article_count}A/{r.event_count}E  curated: {r.curated_count}  "
              f"calls: {len(r.agent_runs)}  tokens: {tokens}  "
              f"warnings: {len(r.warnings)}  review: {len(r.review_notes)}")
        if r.error:
            print(f"        error: {r.error}")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # HTTP clients log every request URL at INFO, and the 511 API key travels in the URL.
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="GTA Traffic Intelligence")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--dry-run", action="store_true", help="with run/schedule: never send the email")
    args = parser.parse_args()

    if args.command == "check-db":
        try:
            print(f"Connected: {check_connection()}")
        except Exception as exc:
            print(f"Database connection failed: {exc}", file=sys.stderr)
            return 1
    elif args.command == "create-tables":
        create_tables()
        print("Tables created.")
    elif args.command == "ingest":
        print_ingest(pipeline.run_ingestion())
    elif args.command == "preview":
        return print_report(pipeline.build_and_deliver(send=False))
    elif args.command == "run":
        return print_report(pipeline.run_daily(send=not args.dry_run))
    elif args.command == "schedule":
        pipeline.run_on_schedule(send=not args.dry_run)
    elif args.command == "audit":
        print_audit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
