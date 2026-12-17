"""Send email through Gmail's SMTP server.
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage

from app import config

logger = logging.getLogger(__name__)


class EmailConfigError(RuntimeError):
    pass


def build_message(subject: str, html: str, text: str, sender: str, recipient: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


def send_email(subject: str, html: str, text: str, recipient: str | None = None) -> str:
    """Send the email and return the recipient. By default it goes to GMAIL_ADDRESS itself."""
    sender, password = config.gmail_address(), config.gmail_app_password()
    if not sender or not password:
        raise EmailConfigError("GMAIL_ADDRESS and GMAIL_APP_PASSWORD must be set in .env")
    recipient = recipient or config.email_recipient()

    msg = build_message(subject, html, text, sender, recipient)
    with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT,
                          context=ssl.create_default_context(), timeout=30) as smtp:
        smtp.login(sender, password)
        smtp.send_message(msg)
    logger.info("Email sent to %s", recipient)
    return recipient
