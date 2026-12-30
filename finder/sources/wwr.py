from __future__ import annotations

from datetime import datetime

import feedparser

from ..models import FetchResult, Job
from ..settings import SourceConfig
from ..util import parse_datetime
from .base import SourceError, decode, get_bytes, guarded, make_job


def parse_feed(content: bytes, now: datetime, source: str, max_desc: int,
               default_url: str = "") -> list[Job]:
    lowered = content[:500].lstrip().lower()
    if lowered.startswith(b"<!doctype html") or lowered.startswith(b"<html"):
        raise SourceError("HTML returned instead of a feed")
    parsed = feedparser.parse(content)
    entries = list(parsed.entries)
    if not entries:
        if parsed.bozo:
            raise SourceError(f"invalid feed: {parsed.get('bozo_exception', 'unknown')}")
        return []
    jobs: list[Job] = []
    for entry in entries:
        title = entry.get("title") or ""
        desc = entry.get("description") or entry.get("summary") or ""
        url = entry.get("link") or ""
        posted = parse_datetime(entry.get("published") or entry.get("updated"))
        company = None
        if ":" in title:
            prefix, remainder = title.split(":", 1)
            if prefix.strip() and remainder.strip():
                company, title = prefix.strip(), remainder.strip()
        jobs.append(make_job(source, title, desc, url or default_url, company, posted, max_desc))
    return jobs


def fetch(cfg: SourceConfig, now: datetime, last_fetch: datetime | None,
          user_agent: str, max_desc: int = 6000) -> FetchResult:
    def load() -> list[Job]:
        content = get_bytes(cfg.url, cfg, user_agent)
        if b"<html" in content[:1000].lower():
            raise SourceError("HTML returned instead of a feed")
        return parse_feed(content, now, cfg.name, max_desc, cfg.url)

    return guarded(cfg, now, last_fetch, load)
