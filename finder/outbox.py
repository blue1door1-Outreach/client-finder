from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .models import DraftResult, Job, Profile
from .notify import SendResult
from .settings import Config
from .submit import copy_ready_text, email_eligible, submit_pending
from .util import to_iso


@dataclass(slots=True)
class ApprovalOutcome:
    answer: str
    delivered: str | None = None
    error: str | None = None
    expired: bool = False
    fallback: bool = False
    tokens_used: int = 0
    notices: list[str] = field(default_factory=list)


def _entries(store: Any) -> dict[str, dict[str, Any]]:
    box = store.data.get("approval_outbox")
    if not isinstance(box, dict):
        box = {}
        store.data["approval_outbox"] = box
    return box


def enqueue(store: Any, job_id: str, pending: dict[str, Any], now: datetime) -> None:
    _entries(store)[job_id] = {
        "job": pending.get("job") or {},
        "draft": pending.get("draft") or {},
        "status": "queued",
        "created": to_iso(now),
    }


def has_entry(store: Any, job_id: str) -> bool:
    return job_id in _entries(store)


def _send(notifier: Any, body: str) -> SendResult:
    try:
        return notifier.send_text(body)
    except Exception as exc:
        return SendResult(False, error=f"{type(exc).__name__}: {exc}"[:240])


def _prepare(entry: dict[str, Any], job: Job, draft: DraftResult, store: Any,
             config: Config, profile: Profile, now: datetime) -> bool:
    """Advance a non-final outbox entry to a deliverable body; returns fallback flag."""
    status = entry.get("status")
    if status == "queued":
        if email_eligible(job, draft, config):
            entry["status"] = "emailing"
            store.save(now)
            result = submit_pending(job, draft, profile, config)
            if result.sent:
                entry["status"] = "email_sent"
                entry["body"] = f"Emailed {result.recipient} with the approved proposal."
                entry["fallback"] = False
            else:
                entry["status"] = "fallback"
                entry["body"] = result.body
                entry["fallback"] = True
            entry["error"] = result.error
        else:
            result = submit_pending(job, draft, profile, config)
            entry["status"] = "fallback"
            entry["body"] = result.body
            entry["fallback"] = True
            entry["error"] = result.error
        store.save(now)
    elif status == "emailing":
        note = ("A previous email attempt was interrupted and was not retried. "
                "Verify whether it was sent before using this copy-ready proposal.")
        entry["status"] = "fallback"
        entry["body"] = copy_ready_text(job, draft, profile) + "\n\nNote: " + note
        entry["fallback"] = True
        entry["error"] = "email delivery interrupted"
        store.save(now)
    elif status not in {"email_sent", "fallback"}:
        entry["status"] = "fallback"
        entry["body"] = copy_ready_text(job, draft, profile)
        entry["fallback"] = True
        store.save(now)
    return bool(entry.get("fallback", entry.get("status") == "fallback"))


def deliver(job_id: str, store: Any, config: Config, profile: Profile,
            notifier: Any, now: datetime) -> ApprovalOutcome:
    entry = _entries(store).get(job_id)
    if entry is None:
        return ApprovalOutcome("Already handled.")
    job = Job.from_dict(entry.get("job") or {})
    draft = DraftResult.from_dict(entry.get("draft") or {})
    fallback = _prepare(entry, job, draft, store, config, profile, now)
    body = str(entry.get("body") or "")
    result = _send(notifier, body)
    if not result.ok:
        entry["last_error"] = result.error
        store.save(now)
        return ApprovalOutcome("Approved, but delivery failed.", body, result.error,
                               fallback=fallback)
    _entries(store).pop(job_id, None)
    store.save(now)
    answer = "Approved; copy-ready sent." if fallback else "Approved."
    return ApprovalOutcome(answer, body, fallback=fallback)


def drain(store: Any, config: Config, profile: Profile, notifier: Any,
          now: datetime) -> list[ApprovalOutcome]:
    return [deliver(job_id, store, config, profile, notifier, now)
            for job_id in list(_entries(store))]
