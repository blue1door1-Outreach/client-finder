from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable

import requests

from ..models import FetchResult, Job
from ..settings import SourceConfig
from ..util import extract_emails, fingerprint, parse_datetime, redact, strip_html, to_iso, truncate

MAX_BYTES = 5_000_000


class SourceError(RuntimeError):
    pass


class SourceHTTPError(SourceError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"HTTP {status}")


def is_due(cfg: SourceConfig, now: datetime, last_fetch: datetime | None) -> bool:
    if last_fetch is None:
        return True
    return now >= last_fetch + timedelta(minutes=cfg.min_interval_minutes)


def describe_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return truncate(redact(text), 240)


def get_bytes(url: str, cfg: SourceConfig, user_agent: str) -> bytes:
    response = requests.get(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/json, text/xml;q=0.9, */*;q=0.5",
        },
        timeout=cfg.timeout_seconds,
    )
    if response.status_code in {403, 429}:
        raise SourceHTTPError(response.status_code)
    response.raise_for_status()
    content = response.content
    if len(content) > MAX_BYTES:
        raise SourceError(f"response larger than {MAX_BYTES} bytes")
    return content


def decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def make_job(source: str, title: str, desc: str, url: str, company: str | None,
             posted_at: datetime | None, max_desc: int) -> Job:
    clean_desc = strip_html(desc)
    clean_title = strip_html(title).strip()[:300] or "Untitled role"
    clean_company = strip_html(company).strip()[:200] if company else None
    clean_url = (url or "").strip()
    fp = fingerprint(clean_title, clean_company, clean_url)
    emails = extract_emails(clean_desc)
    return Job(
        id=fp[:16],
        source=source,
        title=clean_title,
        company=clean_company,
        desc=truncate(clean_desc, max_desc),
        url=clean_url,
        posted_at=to_iso(posted_at) if posted_at else None,
        contact_email=emails[0] if emails else None,
        fingerprint=fp,
    )


def guarded(cfg: SourceConfig, now: datetime, last_fetch: datetime | None,
            loader: Callable[[], list[Job]]) -> FetchResult:
    if not is_due(cfg, now, last_fetch):
        return FetchResult(skipped=True)
    try:
        return FetchResult(jobs=loader())
    except Exception as exc:
        return FetchResult(error=describe_error(exc))
