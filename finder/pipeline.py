from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any, Mapping

from .alerts import evaluate
from .dedupe import dedupe_jobs
from .digest import digest_due, mark_digest, render_digest
from .handler import UpdateHandler
from .metrics import (
    RunRecord, action_minutes, funnel, runs_path, tokens_today, write_run,
)
from .outbox import drain
from .prefilter import filter_jobs
from .process import RunContext, process_jobs, process_queue
from .run_types import RunSummary
from .settings import Config
from .stages import fetch_sources, queue_jobs, seed_jobs
from .util import to_iso, utcnow


def _fetch_stage(config: Config, store: Any, fetchers: Mapping[str, Any],
                 summary: RunSummary, now: datetime) -> list[Any]:
    fetched = fetch_sources(config, store, fetchers, now)
    summary.fetched = len(fetched.jobs)
    for error in fetched.errors:
        summary.error(error)
    store.bump("fetched", len(fetched.jobs), now)
    if config.mode == "SEED":
        summary.queued = 0
        store.bump("seeded", seed_jobs(store, fetched.jobs, now), now)
        store.save(now)
        return []
    return fetched.jobs


def _prefilter_stage(config: Config, store: Any, jobs: list[Any],
                     summary: RunSummary, now: datetime) -> list[Any]:
    deduped = dedupe_jobs(jobs, store.seen)
    store.bump("deduped", len(deduped.unique), now)
    summary.deduped = len(deduped.unique)
    kept = []
    for job, filtered in filter_jobs(deduped.unique, config.prefilter, now,
                                     config.email.blocklist):
        if not filtered.keep:
            store.mark_seen(job.fingerprint, now)
            continue
        job.contact_email = filtered.contact_email
        kept.append(job)
    summary.kept = len(kept)
    store.bump("prefiltered", len(kept), now)
    store.save(now)
    return kept


def run_pipeline(config: Config, profile: Any, store: Any, notifier: Any,
                 llm: Any, fetchers: Mapping[str, Any],
                 telegram: Any = None, now: datetime | None = None,
                 state_error: str | None = None) -> RunSummary:
    now = now or utcnow()
    started = to_iso(now)
    started_mono = time.monotonic()
    summary = RunSummary(config.mode, started=started)
    deadline = started_mono + config.max_run_seconds
    ctx = RunContext(config, profile, store, notifier, llm, now, summary,
                     lambda: time.monotonic() >= deadline)

    if config.mode == "LIVE":
        for outcome in drain(store, config, profile, notifier, now):
            if outcome.error:
                summary.error(f"approval delivery: {outcome.error}")
    if config.mode == "LIVE" and telegram is not None:
        webhook = telegram.delete_webhook()
        if not webhook.ok:
            summary.error(f"deleteWebhook: {webhook.error}")
        poll_deadline = now + timedelta(seconds=config.max_run_seconds)
        _offset, error = telegram.poll(store, UpdateHandler(ctx, telegram).handle, poll_deadline)
        if error:
            summary.error(f"telegram: {error}")

    if not store.data.get("paused") and not ctx.expired():
        if config.mode != "SEED" and store.data.get("llm_queue"):
            if config.secrets.groq_api_key:
                process_queue(ctx)
            else:
                summary.llm_exhausted = True
        if summary.cards < config.max_drafts_per_run and not ctx.expired():
            jobs = _fetch_stage(config, store, fetchers, summary, now)
            if jobs:
                kept = _prefilter_stage(config, store, jobs, summary, now)
                if kept:
                    if config.secrets.groq_api_key:
                        process_jobs(kept, ctx)
                    else:
                        summary.llm_exhausted = True
                        summary.queued += queue_jobs(store, kept, now)
                store.save(now)

    summary.seconds = round(time.monotonic() - started_mono, 2)
    store.bump("runs", 1, now)
    store.bump("run_seconds", int(summary.seconds), now)
    store.bump("actions_minutes", action_minutes(summary.seconds), now)
    if "llm_429" in summary.notices:
        store.bump("llm_429", 1, now)
    store.data["last_run_at"] = to_iso(now)
    store.prune(now, config.seen_retention_days)
    record = RunRecord(
        started=started, finished=to_iso(now), mode=config.mode,
        seconds=summary.seconds, counters=funnel(store, now),
        tokens=tokens_today(store, now), cards=summary.cards,
        queue=len(store.data.get("llm_queue", [])), pending=len(store.pending),
        errors=summary.errors[:10],
    )
    try:
        write_run(runs_path(config.state_path), record)
    except OSError as exc:
        summary.error(f"run log failed: {type(exc).__name__}")

    if config.mode != "SEED":
        if digest_due(config, store, now):
            result = notifier.send_text(render_digest(config, store, now, summary))
            if result.ok:
                mark_digest(store, now)
            else:
                summary.error(f"digest send failed: {result.error}")
        summary.alerts = evaluate(store, config, notifier, now,
                                  summary.llm_exhausted, summary.notices, state_error)
    store.save(now)
    return summary
