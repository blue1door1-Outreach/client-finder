from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .manual import manual_job
from .models import Job
from .settings import Config
from .util import parse_datetime


@dataclass(slots=True)
class CommandOutcome:
    handled: bool = False
    reply: str | None = None
    manual_job: Job | None = None


def _command(text: str) -> tuple[str, str]:
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return "", ""
    return parts[0].split("@", 1)[0].casefold(), (parts[1] if len(parts) > 1 else "")


def _status(store: Any, config: Config) -> str:
    daily = store.daily()
    pending = store.pending
    oldest = "none"
    ages = []
    for item in pending.values():
        created = parse_datetime(item.get("created"))
        if created:
            ages.append((datetime.now(created.tzinfo) - created).total_seconds() / 3600)
    if ages:
        oldest = f"{max(ages):.1f}h"
    sources = []
    for name, health in store.source_health.items():
        sources.append(f"{name}: fail {health.get('fail_streak', 0)}, ok {health.get('success_streak', 0)}")
    return (
        f"Mode: {config.mode}\nPaused: {bool(store.data.get('paused'))}\n"
        f"Pending: {len(pending)} (oldest {oldest})\nSeen: {len(store.seen)}\n"
        f"Today: fetched {daily.get('fetched', 0)}, kept {daily.get('prefiltered', 0)}, "
        f"scored {daily.get('scored', 0)}, drafted {daily.get('drafted', 0)}, "
        f"sent {daily.get('sent', 0)}, approved {daily.get('approved', 0)}, "
        f"rejected {daily.get('rejected', 0)}\nTokens: {daily.get('tokens', 0)}\n"
        "Sources: " + ("; ".join(sources) if sources else "none")
    )


def handle_message(update: dict[str, Any], store: Any, config: Config,
                   now: datetime | None = None) -> CommandOutcome:
    from .util import utcnow

    now = now or utcnow()
    message = update.get("message") or {}
    text = str(message.get("text") or "").strip()
    if not text:
        return CommandOutcome()
    command, args = _command(text)
    if command in {"/start", "/help"}:
        return CommandOutcome(True, "Commands: /draft, /status, /pause, /resume. "
                                    "Upwork is manual-only: use /draft and paste the text.")
    if command == "/pause":
        store.data["paused"] = True
        return CommandOutcome(True, "Paused. Approvals still work; new job cards stop.")
    if command == "/resume":
        store.data["paused"] = False
        return CommandOutcome(True, "Resumed.")
    if command == "/status":
        return CommandOutcome(True, _status(store, config))
    if command == "/draft":
        if not args:
            store.data["awaiting_draft"] = True
            return CommandOutcome(True, "Send the job text (and URL if you have it) in the next message.")
        store.data["awaiting_draft"] = False
        parsed = manual_job(args, now, config.max_desc_chars)
        return CommandOutcome(True, parsed.error, parsed.job)
    if command == "/cancel":
        store.data["awaiting_draft"] = False
        return CommandOutcome(True, "Cancelled.")
    if store.data.get("awaiting_draft"):
        parsed = manual_job(text, now, config.max_desc_chars)
        if parsed.job is None:
            return CommandOutcome(True, parsed.error)
        store.data["awaiting_draft"] = False
        return CommandOutcome(True, "Got it. Scoring and drafting this manually pasted job.", parsed.job)
    return CommandOutcome()
