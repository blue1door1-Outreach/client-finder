from __future__ import annotations

import json
from datetime import datetime

from ..models import FetchResult, Job
from ..settings import SourceConfig
from ..util import parse_datetime
from .base import SourceError, decode, get_bytes, guarded, make_job


def parse_json(content: bytes, now: datetime, source: str, max_desc: int) -> list[Job]:
    try:
        payload = json.loads(decode(content))
    except json.JSONDecodeError as exc:
        raise SourceError(f"invalid JSON: {exc.msg}") from exc
    if isinstance(payload, dict):
        items = payload.get("jobs")
    else:
        items = payload
    if not isinstance(items, list):
        raise SourceError("unexpected JSON shape: expected a list or {jobs: []}")
    jobs: list[Job] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if index == 0 and ("legal" in item or not item.get("id")):
            continue  # RemoteOK's legal notice element
        title = item.get("position") or item.get("title") or ""
        desc = item.get("description") or ""
        url = item.get("url") or item.get("apply_url") or ""
        posted = parse_datetime(item.get("date") or item.get("epoch"))
        jobs.append(make_job(source, str(title), str(desc), str(url),
                             item.get("company"), posted, max_desc))
    return jobs


def fetch(cfg: SourceConfig, now: datetime, last_fetch: datetime | None,
          user_agent: str, max_desc: int = 6000) -> FetchResult:
    def load() -> list[Job]:
        content = get_bytes(cfg.url, cfg, user_agent)
        return parse_json(content, now, cfg.name, max_desc)

    return guarded(cfg, now, last_fetch, load)
