"""Every setting and tunable in one place.
"""

import os
from datetime import time, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()


# ---------- Secrets and per-machine values ----------

def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    return url


def ontario_511_api_key() -> str | None:
    return os.getenv("ONTARIO_511_API_KEY") or None


def gmail_address() -> str | None:
    return os.getenv("GMAIL_ADDRESS") or None


def gmail_app_password() -> str | None:
    # Google displays App Passwords in groups ("abcd efgh ijkl mnop"); the spaces aren't part of it.
    return (os.getenv("GMAIL_APP_PASSWORD") or "").replace(" ", "") or None


def email_recipient() -> str | None:
    """Where the digest goes; defaults to the sender (email to yourself)."""
    return os.getenv("EMAIL_RECIPIENT") or gmail_address()


def digest_time() -> time:
    """Local (Toronto) time the scheduler sends the daily digest, e.g. DIGEST_TIME=06:30."""
    return time.fromisoformat(os.getenv("DIGEST_TIME") or "06:30")


# ---------- Claude ----------

# Claude Haiku 5.5: fast and low-cost ($0.10 / $0.50 per million input / output
# tokens for prompts up to 100K tokens). Override with CLAUDE_MODEL, e.g. claude-opus-5-5.
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL") or "claude-haiku-5-5"
# Calls are streamed, so a high cap is safe. Thinking counts toward it; the Curator's
# answer for ~90 items plus its thinking overflowed 16K on the first live run.
CLAUDE_MAX_TOKENS = 64000

# How much the model reasons per agent (Haiku's default is "medium"). The Curator
# judges ~90 items at once, so it keeps "medium"; the email framing is short, so "low".
AGENT_EFFORT = {"curator": "medium", "digest": "medium", "email": "low"}

# Server-side refusal fallback (re-run a declined request on another model) exists
# for Opus/Sonnet/Fable-class models only. Haiku has none, so it isn't sent there.
CLAUDE_USE_REFUSAL_FALLBACK = not CLAUDE_MODEL.startswith("claude-haiku")


# ---------- Extraction ----------

HTTP_USER_AGENT = "gta-traffic-digest/0.1 (personal, non-commercial RSS reader)"
HTTP_TIMEOUT_SECONDS = 20.0

# Rough box from Milton (west) to Scarborough (east), Lake Ontario (south) to
# just north of Hwy 407. Ontario 511 events outside it are ignored.
GTA_BBOX = {"min_lat": 43.40, "max_lat": 43.90, "min_lon": -80.05, "max_lon": -79.10}

# 400-series highways in and around the GTA. Used by the RSS keyword filter and
# by the guardrail that checks which roads an AI-written entry mentions.
GTA_HIGHWAY_NUMBERS = ["400", "401", "403", "404", "407", "409", "410", "427"]


# ---------- Digest inputs ----------

ARTICLE_LOOKBACK = timedelta(hours=24)  # a daily digest looks back one day
# Only 511 events listed in a recent fetch count as current. If today's 511
# fetch failed, yesterday's events are NOT shown as current.
EVENT_SEEN_WINDOW = timedelta(hours=3)
MAX_ARTICLES = 60                 # caps the Curator's input
ARTICLE_CONTENT_CHAR_LIMIT = 2000  # keeps one long article from crowding the context


# ---------- Guardrails ----------

# A news article alone can support calling something "active" only if it was
# published this recently. Older reports can describe what happened, not
# what's happening now.
ARTICLE_ACTIVE_MAX_HOURS = 6.0


# ---------- Email ----------

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465  # implicit TLS
# The reader's clock: used for the times agents see, the times in the email,
# and when the scheduler runs.
LOCAL_TZ = ZoneInfo("America/Toronto")
