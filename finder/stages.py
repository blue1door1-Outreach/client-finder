from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from .cards import build_card
from .models import DraftResult, FetchResult, Job, ScoreResult
from .notify import SendResult
from .settings import Config
from .sources.base import is_due
from .util import parse_datetime, to_iso

Fetcher = Callable[[Any, datetime, datetime | None, str, int], FetchResult]


@dataclass(slots=True)
class FetchSummary:
    jobs: list[Job] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _source_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:240]


def fetch_sources(config: Config, store: Any, fetchers: Mapping[str, Fetcher],
                  now: datetime) -> FetchSummary:
    summary = FetchSummary()
    for source in config.source_list():
        health = store.health(source.name)
        last = parse_datetime(health.get("last_fetch"))
        degraded = parse_datetime(health.get("degraded_until"))
        if degraded is not None and now < degraded:
            summary.skipped.append(source.name)
            continue
        if not is_due(source, now, last):
            summary.skipped.append(source.name)
            continue
        fetcher = fetchers.get(source.name)
        if fetcher is None:
            summary.errors.append(f"{source.name}: no fetcher configured")
            continue
        try:
            result = fetcher(source, now, last, config.user_agent, config.max_desc_chars)
        except Exception as exc:
            result = FetchResult(error=_source_error(exc))
        if result.skipped:
            summary.skipped.append(source.name)
            continue
        health["last_fetch"] = to_iso(now)
        if result.error:
            health["fail_streak"] = int(health.get("fail_streak", 0)) + 1
            health["success_streak"] = 0
            health["empty_streak"] = 0
            health["last_error"] = result.error
            health["degraded_until"] = to_iso(now + timedelta(minutes=source.backoff_minutes))
            summary.errors.append(f"{source.name}: {result.error}")
            continue
        health["fail_streak"] = 0
        health["success_streak"] = int(health.get("success_streak", 0)) + 1
        health["empty_streak"] = int(health.get("empty_streak", 0)) + 1 if not result.jobs else 0
        health["last_success"] = to_iso(now)
        health["last_error"] = None
        health["degraded_until"] = None
        summary.jobs.extend(result.jobs)
    store.save(now)
    return summary


def seed_jobs(store: Any, jobs: list[Job], now: datetime) -> int:
    seeded = 0
    for job in jobs:
        if job.fingerprint:
            store.mark_seen(job.fingerprint, now)
            seeded += 1
    store.save(now)
    return seeded


def queue_jobs(store: Any, jobs: list[Job], now: datetime) -> int:
    for job in jobs:
        store.queue_job(job.to_dict())
        if job.fingerprint:
            store.mark_seen(job.fingerprint, now)
    store.save(now)
    return len(jobs)


def source_label(config: Config, source: str) -> str:
    found = config.sources.get(source)
    return found.label if found else source


def deliver_card(job: Job, score: ScoreResult, draft: DraftResult, config: Config,
                 store: Any, notifier: Any, now: datetime, live: bool) -> tuple[bool, str | None]:
    card = build_card(job, score, draft, source_label(config, job.source), job.contact_email)
    if live:
        store.put_pending(job.to_dict(), draft.to_dict(), score.to_dict(), "sending", now)
        store.mark_seen(job.fingerprint, now)
        store.save(now)
        try:
            result = notifier.send_card(card)
        except Exception as exc:
            result = SendResult(False, error=_source_error(exc))
        pending = store.pending.get(job.id)
        if pending is not None:
            pending["tg_message_id"] = result.message_id
            pending["status"] = "pending" if result.ok else "send_failed"
            pending["send_error"] = result.error
        store.save(now)
        return result.ok, result.error
    try:
        result = notifier.send_card(card)
    except Exception as exc:
        result = SendResult(False, error=_source_error(exc))
    store.mark_seen(job.fingerprint, now)
    store.save(now)
    return result.ok, result.error
