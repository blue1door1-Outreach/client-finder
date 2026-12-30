from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .artifacts import ScoreResult
from .cards import build_card
from .draft import draft_proposal
from .llm import LLMClient
from .models import Job, Profile
from .notify import ConsoleNotifier, TelegramNotifier
from .outbox import ApprovalOutcome, deliver, enqueue, has_entry
from .settings import Config
from .util import parse_datetime, to_iso, utcnow
from .validate import validate_draft

Notifier = ConsoleNotifier | TelegramNotifier


def _record(store: Any, status: str, now: datetime) -> None:
    store.bump(status, 1, now)
    recent = store.data.setdefault("metrics", {}).setdefault("recent_decisions", [])
    recent.append({"status": status, "ts": to_iso(now)})
    del recent[:-100]


def _expired(pending: dict[str, Any], now: datetime, hours: int) -> bool:
    created = parse_datetime(pending.get("created"))
    return created is not None and now - created > timedelta(hours=hours)


def _source_label(config: Config, source: str) -> str:
    found = config.sources.get(source)
    return found.label if found else source


def approve(job_id: str, store: Any, config: Config, profile: Profile,
            notifier: Notifier, now: datetime | None = None) -> ApprovalOutcome:
    now = now or utcnow()
    pending = store.pending.get(job_id)
    if pending is None:
        if job_id in store.handled:
            if has_entry(store, job_id):
                return deliver(job_id, store, config, profile, notifier, now)
            return ApprovalOutcome("Already handled.")
        return ApprovalOutcome("Not found; it may have expired.")
    if _expired(pending, now, config.telegram.pending_ttl_hours):
        store.pop_pending(job_id)
        store.mark_handled(job_id, "expired", now)
        _record(store, "expired", now)
        store.save(now)
        return ApprovalOutcome("Expired (past the pending TTL).", expired=True)
    store.pop_pending(job_id)
    store.mark_handled(job_id, "approved", now)
    _record(store, "approved", now)
    enqueue(store, job_id, pending, now)
    store.save(now)
    return deliver(job_id, store, config, profile, notifier, now)


def reject(job_id: str, store: Any, config: Config, now: datetime | None = None) -> ApprovalOutcome:
    now = now or utcnow()
    pending = store.pending.get(job_id)
    if pending is None:
        if job_id in store.handled:
            return ApprovalOutcome("Already handled.")
        return ApprovalOutcome("Not found; it may have expired.")
    store.pop_pending(job_id)
    store.mark_handled(job_id, "rejected", now)
    _record(store, "rejected", now)
    store.save(now)
    return ApprovalOutcome("Rejected.")


def regenerate(job_id: str, store: Any, config: Config, profile: Profile,
               llm: LLMClient, notifier: Notifier, now: datetime | None = None) -> ApprovalOutcome:
    now = now or utcnow()
    pending = store.pending.get(job_id)
    if pending is None:
        return ApprovalOutcome("Already handled." if job_id in store.handled else "Not found; it may have expired.")
    if _expired(pending, now, config.telegram.pending_ttl_hours):
        store.pop_pending(job_id)
        store.mark_handled(job_id, "expired", now)
        _record(store, "expired", now)
        store.save(now)
        return ApprovalOutcome("Expired (past the pending TTL).", expired=True)
    daily_used = int(store.daily(now).get("tokens", 0))
    if daily_used >= int(config.llm.daily_token_limit * config.llm.daily_budget_stop_fraction):
        return ApprovalOutcome("Daily token budget is above 80%; try again tomorrow.")
    job = Job.from_dict(pending.get("job") or {})
    first = draft_proposal(llm, profile, job, config.llm.max_tokens_draft)
    tokens = first.tokens_used
    notices = list(first.notices)
    if first.result is None:
        return ApprovalOutcome("Regeneration failed; pending card kept.", error=first.error,
                               tokens_used=tokens, notices=notices)
    draft = first.result
    check = validate_draft(draft, job, profile, config.validation)
    if not check.passed:
        second = draft_proposal(llm, profile, job, config.llm.max_tokens_draft, check.violations)
        tokens += second.tokens_used
        notices.extend(item for item in second.notices if item not in notices)
        if second.result is None:
            return ApprovalOutcome("Regeneration failed; pending card kept.", error=second.error,
                                   tokens_used=tokens, notices=notices)
        draft = second.result
        check = validate_draft(draft, job, profile, config.validation)
    if not check.passed:
        if config.validation.on_second_fail == "drop":
            store.pop_pending(job_id)
            store.mark_handled(job_id, "dropped", now)
            _record(store, "dropped", now)
            store.save(now)
            return ApprovalOutcome("Still invalid after regeneration; draft dropped.",
                                   tokens_used=tokens, notices=notices)
        draft.needs_edit = True
        draft.violations = check.violations
    pending["draft"] = draft.to_dict()
    pending["status"] = "pending"
    score = ScoreResult.from_dict(pending.get("score") or {"score": 0})
    card = build_card(job, score, draft, _source_label(config, job.source), job.contact_email)
    sent = notifier.edit_card(pending.get("tg_message_id"), card)
    if sent.ok and sent.message_id:
        pending["tg_message_id"] = sent.message_id
    store.save(now)
    if not sent.ok:
        return ApprovalOutcome("Regenerated, but the card edit failed.", error=sent.error,
                               tokens_used=tokens, notices=notices)
    note = "Regenerated with a needs-edit warning." if draft.needs_edit else "Regenerated."
    return ApprovalOutcome(note, tokens_used=tokens, notices=notices)
