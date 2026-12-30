from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from .authoring import author_job
from .metrics import record_validation, tokens_today
from .models import Job, Profile
from .prefilter import pick_contact
from .run_types import RunSummary
from .settings import Config
from .stages import deliver_card, queue_jobs


@dataclass(slots=True)
class RunContext:
    config: Config
    profile: Profile
    store: Any
    notifier: Any
    llm: Any
    now: datetime
    summary: RunSummary
    expired: Callable[[], bool]


def budget_high(ctx: RunContext) -> bool:
    limit = ctx.config.llm.daily_token_limit
    used = tokens_today(ctx.store, ctx.now)
    return used >= int(limit * ctx.config.llm.daily_budget_stop_fraction)


def process_one(job: Job, ctx: RunContext) -> str:
    job.contact_email = pick_contact(job, ctx.config.email.blocklist)[0]
    outcome = author_job(ctx.llm, ctx.profile, job, ctx.config,
                         daily_used=tokens_today(ctx.store, ctx.now))
    if outcome.tokens_used:
        ctx.store.bump("tokens", outcome.tokens_used, ctx.now)
        ctx.summary.token_total += outcome.tokens_used
    for notice in outcome.notices:
        if notice not in ctx.summary.notices:
            ctx.summary.notices.append(notice)

    if outcome.score is not None:
        ctx.store.bump("scored", 1, ctx.now)
        ctx.summary.scored += 1
        if outcome.score.score >= ctx.config.min_score:
            ctx.store.bump("threshold", 1, ctx.now)
            ctx.summary.threshold += 1
    if outcome.exhausted or outcome.stage == "budget_paused":
        ctx.summary.llm_exhausted = True
        ctx.store.save(ctx.now)
        return "stop"
    if outcome.score is None:
        ctx.store.mark_seen(job.fingerprint, ctx.now)
        ctx.store.save(ctx.now)
        ctx.summary.error(f"score failed: {outcome.error or outcome.stage}")
        return "skip"
    if outcome.stage == "below_threshold":
        ctx.store.mark_seen(job.fingerprint, ctx.now)
        ctx.store.save(ctx.now)
        return "skip"
    if outcome.draft is None:
        ctx.store.mark_seen(job.fingerprint, ctx.now)
        ctx.store.save(ctx.now)
        ctx.summary.error(f"draft failed: {outcome.error or outcome.stage}")
        return "skip"

    ctx.store.bump("drafted", 1, ctx.now)
    ctx.summary.drafted += 1
    passed = outcome.validated
    record_validation(ctx.store, passed, ctx.now)
    if passed:
        ctx.store.bump("validated", 1, ctx.now)
        ctx.summary.validated += 1
    elif outcome.needs_edit:
        ctx.store.bump("needs_edit", 1, ctx.now)
    elif outcome.dropped:
        ctx.store.bump("dropped", 1, ctx.now)

    if outcome.dropped:
        ctx.store.mark_seen(job.fingerprint, ctx.now)
        ctx.store.save(ctx.now)
        return "skip"

    live = ctx.config.mode == "LIVE"
    ok, error = deliver_card(job, outcome.score, outcome.draft, ctx.config,
                             ctx.store, ctx.notifier, ctx.now, live)
    if ok:
        ctx.store.bump("sent", 1, ctx.now)
        ctx.summary.cards += 1
        return "sent"
    ctx.store.bump("send_failed", 1, ctx.now)
    ctx.summary.error(f"card send failed: {error}")
    return "failed"


def process_jobs(jobs: list[Job], ctx: RunContext) -> None:
    for index, job in enumerate(jobs):
        if ctx.expired():
            ctx.summary.error("deadline reached; remaining jobs left unseen")
            break
        if ctx.summary.cards >= ctx.config.max_drafts_per_run:
            break
        if budget_high(ctx):
            queued = queue_jobs(ctx.store, jobs[index:], ctx.now)
            ctx.summary.queued += queued
            ctx.summary.llm_exhausted = True
            break
        action = process_one(job, ctx)
        if action == "stop":
            queued = queue_jobs(ctx.store, jobs[index:], ctx.now)
            ctx.summary.queued += queued
            break
        if action == "failed":
            break


def process_queue(ctx: RunContext) -> None:
    queue = ctx.store.data.setdefault("llm_queue", [])
    while queue and ctx.summary.cards < ctx.config.max_drafts_per_run:
        if ctx.expired() or budget_high(ctx):
            if budget_high(ctx):
                ctx.summary.llm_exhausted = True
            break
        job = Job.from_dict(queue[0])
        if job.id in ctx.store.pending or job.id in ctx.store.handled:
            queue.pop(0)
            ctx.store.save(ctx.now)
            continue
        action = process_one(job, ctx)
        if action == "stop":
            break
        queue.pop(0)
        ctx.store.save(ctx.now)
