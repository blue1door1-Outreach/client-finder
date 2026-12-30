from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime

from .models import Job
from .sources.base import make_job
from .text import normalize_key
from .urls import fingerprint
from .util import truncate

_URL = re.compile(r"https?://[^\s<>()\[\]{}\"']+", re.I)


@dataclass(slots=True)
class ManualResult:
    job: Job | None = None
    error: str | None = None


def manual_job(text: str, now: datetime, max_desc: int = 6000) -> ManualResult:
    raw = (text or "").strip()
    if not raw:
        return ManualResult(error="Empty paste.")
    match = _URL.search(raw)
    url = match.group(0).rstrip(".,;:!?") if match else ""
    without_url = _URL.sub(" ", raw).strip()
    if url and len(without_url) < 40:
        return ManualResult(error="Paste the job text as well as the URL; I do not fetch login-walled pages.")
    if len(without_url) < 80:
        return ManualResult(error="Paste at least a few sentences of the job description.")
    first_line = next((line.strip() for line in without_url.splitlines() if line.strip()), "")
    title = truncate(first_line, 120) or "Pasted job"
    job = make_job("manual", title, raw, url, None, now, max_desc)
    # Manual posts need URL (or full-text) identity: first lines repeat across Upwork jobs.
    fp = (fingerprint("", None, url) if url else
          hashlib.sha256(normalize_key(raw).encode("utf-8")).hexdigest()[:32])
    job.fingerprint = fp
    job.id = fp[:16]
    return ManualResult(job=job)
