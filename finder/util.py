"""Small utility facade; implementations live in focused modules."""
from __future__ import annotations

from .contacts import extract_emails, is_safe_email
from .dates import parse_datetime, to_iso, utcnow
from .io_util import atomic_write_text
from .models import DraftResult, Fact, Job, Profile, ScoreResult
from .redaction import redact
from .text import normalize_key, strip_html, truncate, word_count
from .urls import fingerprint, normalize_url

__all__ = [
    "DraftResult", "Fact", "Job", "Profile", "ScoreResult",
    "atomic_write_text", "extract_emails", "fingerprint", "is_safe_email",
    "normalize_key", "normalize_url", "parse_datetime", "redact", "strip_html",
    "to_iso", "truncate", "utcnow", "word_count",
]
