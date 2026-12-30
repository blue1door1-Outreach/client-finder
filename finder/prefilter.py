from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .models import Job
from .settings import PrefilterConfig
from .util import extract_emails, is_safe_email, parse_datetime

SCAM_PATTERNS: dict[str, re.Pattern[str]] = {
    "upfront_fee": re.compile(
        r"\b(upfront|registration|joining|onboarding|training|processing|security)\s+"
        r"(fee|payment|deposit)\b|\bpay\s+(a\s+|the\s+)?(fee|deposit)\b", re.I),
    "pay_to_apply": re.compile(r"\b(pay|payment|fee)\s+to\s+apply\b|\bapplication\s+fee\b", re.I),
    "crypto_payment": re.compile(
        r"\b(paid|salary|wages?|compensation|payment)\b[^.\n]{0,40}"
        r"\b(crypto|bitcoin|btc|usdt|ethereum)\b|"
        r"\b(crypto|bitcoin)\s+(only|salary|compensation)\b", re.I),
    "whatsapp_telegram_only": re.compile(
        r"\b(whatsapp|telegram)\s*(only|me|us)\b|"
        r"\b(contact|dm|message|reach|apply)\b(?:\s+\w+){0,4}\s+(only\s+)?(on|via)\s+"
        r"(whatsapp|telegram)\b|"
        r"\b(whatsapp|telegram)\s*(number|handle|id|contact)\s*[:=]", re.I),
    "wire_or_gift_card": re.compile(
        r"\bwestern\s*union\b|\bwire\s+transfer\b|\bgift\s+card\b|\bcashier'?s?\s+check\b", re.I),
}


@dataclass(slots=True)
class FilterResult:
    keep: bool
    reasons: list[str] = field(default_factory=list)
    contact_email: str | None = None

    @property
    def scam_flags(self) -> list[str]:
        return [reason for reason in self.reasons if reason.startswith("scam:")]


def _keyword_hit(text: str, keyword: str) -> bool:
    if not keyword:
        return False
    if " " in keyword:
        return keyword in text
    return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text) is not None


def pick_contact(job: Job, blocklist: tuple[str, ...]) -> tuple[str | None, bool]:
    candidates: list[str] = []
    if job.contact_email and is_safe_email(job.contact_email):
        candidates.append(job.contact_email.lower())
    candidates.extend(extract_emails(job.desc))
    for email in candidates:
        lowered = email.casefold()
        if any(lowered.startswith(prefix) or lowered.endswith("@" + prefix) for prefix in blocklist):
            continue
        return email, False
    return None, bool(candidates)


def prefilter_job(job: Job, cfg: PrefilterConfig, now: datetime,
                  email_blocklist: tuple[str, ...] = ()) -> FilterResult:
    text = f"{job.title}\n{job.desc}".casefold()
    reasons: list[str] = []
    checks: list[bool] = []

    checks.append(bool(job.url and job.url.startswith("http")))
    if not checks[-1]:
        reasons.append("reject:missing_url")
    checks.append(len(job.desc.strip()) >= cfg.min_desc_chars)
    if not checks[-1]:
        reasons.append("reject:too_short")
    scam_hits = [name for name, pattern in SCAM_PATTERNS.items() if pattern.search(text)]
    checks.append(not scam_hits)
    reasons.extend(f"scam:{name}" for name in scam_hits)
    include = [kw for kw in cfg.include_keywords if _keyword_hit(text, kw)]
    checks.append(not cfg.include_keywords or bool(include))
    if not include and cfg.include_keywords:
        reasons.append("reject:no_include_keyword")
    exclude = [kw for kw in cfg.exclude_keywords if _keyword_hit(text, kw)]
    checks.append(not exclude)
    reasons.extend(f"reject:exclude:{kw}" for kw in exclude)
    posted = parse_datetime(job.posted_at)
    if posted is None:
        reasons.append("note:undated")
    elif posted < now - timedelta(days=cfg.max_age_days):
        checks.append(False)
        reasons.append("reject:too_old")
    else:
        checks.append(True)
    contact, blocked = pick_contact(job, email_blocklist)
    if blocked:
        reasons.append("note:blocked_contact")
    if include:
        reasons.append("match:" + include[0])
    return FilterResult(keep=all(checks), reasons=reasons, contact_email=contact)


def filter_jobs(jobs: list[Job], cfg: PrefilterConfig, now: datetime,
                email_blocklist: tuple[str, ...] = ()) -> list[tuple[Job, FilterResult]]:
    return [(job, prefilter_job(job, cfg, now, email_blocklist)) for job in jobs]
