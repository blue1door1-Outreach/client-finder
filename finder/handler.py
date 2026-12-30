from __future__ import annotations

from typing import Any

from .approvals import approve, regenerate, reject
from .cards import parse_callback
from .commands import handle_message
from .process import RunContext, process_one


class UpdateHandler:
    """Routes authorized Telegram messages and button taps."""

    def __init__(self, ctx: RunContext, telegram: Any) -> None:
        self.ctx = ctx
        self.telegram = telegram

    def handle(self, update: dict[str, Any]) -> None:
        if isinstance(update.get("callback_query"), dict):
            self._callback(update["callback_query"])
        elif isinstance(update.get("message"), dict):
            self._message(update)

    def _message(self, update: dict[str, Any]) -> None:
        outcome = handle_message(update, self.ctx.store, self.ctx.config, self.ctx.now)
        if not outcome.handled:
            return
        if outcome.manual_job is not None:
            if self.ctx.store.is_seen(outcome.manual_job.fingerprint):
                self.ctx.notifier.send_text(
                    "This job was already processed; nothing new was sent. "
                    "Paste a different job with /draft."
                )
                return
        if outcome.reply:
            self.ctx.notifier.send_text(outcome.reply)
        if outcome.manual_job is None:
            return
        result = process_one(outcome.manual_job, self.ctx)
        if result != "sent":
            self.ctx.notifier.send_text(
                "Manual job was not sent as a card (below threshold, invalid draft, "
                "or LLM unavailable). See /status."
            )

    def _callback(self, callback: dict[str, Any]) -> None:
        callback_id = str(callback.get("id") or "")
        parsed = parse_callback(str(callback.get("data") or ""))
        if parsed is None:
            self.telegram.answer_callback(callback_id, "Unknown action.")
            return
        action, job_id = parsed
        if action == "approve":
            outcome = approve(job_id, self.ctx.store, self.ctx.config, self.ctx.profile,
                              self.ctx.notifier, self.ctx.now)
        elif action == "reject":
            outcome = reject(job_id, self.ctx.store, self.ctx.config, self.ctx.now)
        else:
            outcome = regenerate(job_id, self.ctx.store, self.ctx.config, self.ctx.profile,
                                 self.ctx.llm, self.ctx.notifier, self.ctx.now)
            self._record_llm(outcome)
        self.telegram.answer_callback(callback_id, outcome.answer)

    def _record_llm(self, outcome: Any) -> None:
        if outcome.tokens_used:
            self.ctx.store.bump("tokens", outcome.tokens_used, self.ctx.now)
            self.ctx.summary.token_total += outcome.tokens_used
        for notice in outcome.notices:
            if notice not in self.ctx.summary.notices:
                self.ctx.summary.notices.append(notice)
        if outcome.tokens_used or outcome.notices:
            self.ctx.store.save(self.ctx.now)
