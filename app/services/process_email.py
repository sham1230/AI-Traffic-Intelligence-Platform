"""Coordinate email generation and delivery for a finished digest.
"""

import logging
from datetime import datetime
from pathlib import Path

import anthropic
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from app.agent.context import local
from app.agent.email_agent import run_email
from app.agent.llm import AgentError
from app.agent.schemas import EmailContent, EmailDraft, TrafficDigest
from app.services.email import send_email
from app.services.process_digest import DigestPipelineResult

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

# status -> (label shown to the reader, colour used in the HTML)
STATUS_LABELS = {
    "active": ("ACTIVE", "#b42318"),
    "scheduled": ("SCHEDULED", "#175cd3"),
    "historical": ("EARLIER REPORT", "#667085"),
    "unclear": ("STATUS UNCLEAR", "#b54708"),
}


def local_time(ts: datetime | None) -> str:
    """UTC -> reader's local time, e.g. 'Tue Dec 15, 7:30 AM'."""
    if ts is None:
        return "time not reported"
    return local(ts).strftime("%a %b %d, %I:%M %p").replace(" 0", " ")


_env = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=select_autoescape(["html"]),  # escape .html templates, not .txt
    trim_blocks=True,
    lstrip_blocks=True,
    undefined=StrictUndefined,  # a typo in a template variable fails loudly
)
_env.filters["local_time"] = local_time
_env.globals["status_labels"] = STATUS_LABELS


def render_email(digest: TrafficDigest, draft: EmailDraft) -> tuple[str, str]:
    """Render the (html, text) bodies. No model involved."""
    variables = {"digest": digest, "draft": draft}
    html = _env.get_template("digest_email.html").render(variables)
    text = _env.get_template("digest_email.txt").render(variables)
    return html, text


def deliver_digest(
    result: DigestPipelineResult,
    send: bool = True,
    client: anthropic.Anthropic | None = None,
) -> EmailContent:
    """Generate the email with the Email Agent, render it, then send it unless send=False."""
    try:
        framing = run_email(result.digest, result.profile, client=client)
    except AgentError as exc:
        exc.runs = result.runs + exc.runs  # keep the earlier calls in the audit
        raise
    html, text = render_email(result.digest, framing.draft)
    email = EmailContent(subject=framing.draft.subject, html=html, text=text, metadata=framing.metadata)

    if send:
        send_email(email.subject, email.html, email.text)
    else:
        logger.info("Dry run: email generated but not sent (subject: %s)", email.subject)
    return email
