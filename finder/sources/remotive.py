from __future__ import annotations

import json
from datetime import datetime

from ..models import FetchResult, Job
from ..settings import SourceConfig
from ..util import parse_datetime
from .base import SourceError, decode, get_bytes, guarded, make_job


def parse_remotive(content: bytes, now: datetime, source: str, max_desc: int) -> list[Job]:
    try:
        payload = json.loads(decode(content))
    except json.JSONDecodeError as exc:
        raise SourceError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise SourceError("unexpected Remotive shape: missing jobs list")
    jobs: list[Job] = []
    for item in payload["jobs"]:
        if not isinstance(item, dict):
            continue
        posted = parse_datetime(item.get("publication_date"))
        jobs.append(make_job(
            source,
            str(item.get("title") or ""),
            str(item.get("description") or ""),
            str(item.get("url") or ""),
            item.get("company_name"),
            posted,
            max_desc,
        ))
    return jobs


def fetch(cfg: SourceConfig, now: datetime, last_fetch: datetime | None,
          user_agent: str, max_desc: int = 6000) -> FetchResult:
    def load() -> list[Job]:
        content = get_bytes(cfg.url, cfg, user_agent)
        return parse_remotive(content, now, cfg.name, max_desc)

    return guarded(cfg, now, last_fetch, load)
