from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any

from .models import DraftResult, Job, ScoreResult

ACTIONS = {"ap": "approve", "rj": "reject", "rg": "regenerate"}


@dataclass(slots=True)
class Card:
    job_id: str
    html: str
    plain: str
    reply_markup: dict[str, Any]


def _safe_url(url: str) -> bool:
    return url.startswith("https://") or url.startswith("http://")


def make_callback(action: str, job_id: str) -> str:
    value = f"{action}:{job_id}"
    if len(value.encode("utf-8")) > 64:
        raise ValueError("callback_data exceeds 64 bytes")
    return value


def parse_callback(data: str) -> tuple[str, str] | None:
    if not data or ":" not in data:
        return None
    prefix, job_id = data.split(":", 1)
    if prefix not in ACTIONS or not job_id or len(job_id) > 40:
        return None
    if not all(char.isalnum() or char in "-_" for char in job_id):
        return None
    return ACTIONS[prefix], job_id


def build_card(job: Job, score: ScoreResult, draft: DraftResult,
               source_label: str, recipient: str | None) -> Card:
    title = job.title or "Untitled role"
    company = job.company or "Unknown company"
    flags = "; ".join(score.red_flags) if score.red_flags else "none"
    facts = ", ".join(draft.used_fact_ids) if draft.used_fact_ids else "none"
    status = ""
    if draft.needs_edit:
        status = "NEEDS EDIT: " + ("; ".join(draft.violations) or "validation failed") + "\n"
    recipient_line = f"Recipient: {recipient}\n" if recipient else "Recipient: none (copy-ready)\n"
    link_html = (f'<a href="{html.escape(job.url, quote=True)}">Open original job</a>'
                 if _safe_url(job.url) else html.escape(job.url))
    body_html = (
        f"<b>{html.escape(title)}</b>\n"
        f"{html.escape(company)}\n"
        f"Source: {html.escape(source_label)}\n"
        f"Score: {score.score}/10\n"
        f"Link: {link_html}\n"
        f"Red flags: {html.escape(flags)}\n"
        f"{recipient_line}"
        f"Facts: {html.escape(facts)}\n"
        f"{html.escape(status)}"
        f"\n{html.escape(draft.full_text)}"
    )
    body_plain = (
        f"{title}\n{company}\nSource: {source_label}\nScore: {score.score}/10\n"
        f"Link: {job.url}\nRed flags: {flags}\n{recipient_line}Facts: {facts}\n{status}\n"
        f"{draft.full_text}"
    )
    keyboard = {
        "inline_keyboard": [[
            {"text": "Approve", "callback_data": make_callback("ap", job.id)},
            {"text": "Reject", "callback_data": make_callback("rj", job.id)},
            {"text": "Regenerate", "callback_data": make_callback("rg", job.id)},
        ]]
    }
    return Card(job_id=job.id, html=body_html, plain=body_plain, reply_markup=keyboard)


def split_text(text: str, limit: int = 4096) -> list[str]:
    if limit < 1:
        raise ValueError("limit must be positive")
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut])
        remaining = remaining[cut:].lstrip("\n ")
    if remaining:
        chunks.append(remaining)
    return chunks
