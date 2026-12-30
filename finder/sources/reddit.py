from __future__ import annotations

from datetime import datetime

import feedparser

from ..models import FetchResult, Job
from ..settings import SourceConfig
from ..util import parse_datetime
from .base import SourceError, get_bytes, guarded, make_job


def parse_reddit(content: bytes, now: datetime, source: str, max_desc: int,
                 default_url: str = "") -> list[Job]:
    lowered = content[:500].lstrip().lower()
    if lowered.startswith(b"<!doctype html") or lowered.startswith(b"<html"):
        raise SourceError("HTML returned instead of RSS")
    parsed = feedparser.parse(content)
    if not parsed.entries and parsed.bozo:
        raise SourceError("invalid RSS")
    jobs: list[Job] = []
    for entry in parsed.entries:
        content_value = ""
        raw_content = entry.get("content")
        if isinstance(raw_content, list) and raw_content:
            content_value = raw_content[0].get("value", "")
        desc = entry.get("summary") or content_value or ""
        jobs.append(make_job(
            source,
            str(entry.get("title") or ""),
            str(desc),
            str(entry.get("link") or default_url),
            None,
            parse_datetime(entry.get("published") or entry.get("updated")),
            max_desc,
        ))
    return jobs


def fetch(cfg: SourceConfig, now: datetime, last_fetch: datetime | None,
          user_agent: str, max_desc: int = 6000) -> FetchResult:
    def load() -> list[Job]:
        content = get_bytes(cfg.url, cfg, user_agent)
        return parse_reddit(content, now, cfg.name, max_desc, cfg.url)

    return guarded(cfg, now, last_fetch, load)
