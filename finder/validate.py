from __future__ import annotations

from dataclasses import dataclass, field

from .models import DraftResult, Job, Profile
from .settings import ValidationConfig
from .util import word_count
from .validate_terms import (
    employer_violations, number_violations, tech_violations, url_violations, urls_in,
)


@dataclass(slots=True)
class ValidationResult:
    passed: bool
    violations: list[str] = field(default_factory=list)


def validate_draft(draft: DraftResult, job: Job, profile: Profile,
                   cfg: ValidationConfig) -> ValidationResult:
    violations: list[str] = []
    fact_map = profile.fact_map
    used_ids = list(dict.fromkeys(draft.used_fact_ids))
    missing = [fact_id for fact_id in used_ids if fact_id not in fact_map]
    violations.extend(f"unknown fact id: {fact_id}" for fact_id in missing)
    if len(draft.used_fact_ids) > 2:
        violations.append(f"more than 2 facts used: {len(draft.used_fact_ids)}")

    full_text = draft.full_text.strip()
    if not full_text:
        violations.append("empty proposal")
    count = word_count(full_text)
    if not cfg.word_min <= count <= cfg.word_max:
        violations.append(f"word count {count} outside {cfg.word_min}-{cfg.word_max}")

    lowered = full_text.casefold()
    violations.extend(f"banned phrase: {phrase}" for phrase in cfg.banned_phrases if phrase in lowered)

    used_facts = [fact_map[fact_id] for fact_id in used_ids if fact_id in fact_map]
    allowed_numbers = [number for fact in used_facts for number in fact.numbers]
    allowed_numbers.extend([job.title, job.company or "", job.desc])
    violations.extend(number_violations(full_text, allowed_numbers))

    allowed_tech = list(profile.skills) + [fact.text for fact in used_facts]
    allowed_tech.append(f"{job.title} {job.desc} {job.company or ''}")
    violations.extend(tech_violations(full_text, allowed_tech))

    ledger_texts = [fact.text for fact in profile.facts]
    violations.extend(employer_violations(full_text, ledger_texts, f"{job.title} {job.desc} {job.company or ''}"))

    ledger_urls = list(profile.links)
    for fact in profile.facts:
        ledger_urls.extend(urls_in(fact.text))
    ledger_urls.extend(urls_in(" ".join(profile.identity.get("links") or [])))
    violations.extend(url_violations(full_text, ledger_urls))

    if not draft.question.strip():
        violations.append("missing question")
    if full_text.count("?") != 1:
        violations.append("proposal must contain exactly one question mark")
    if not full_text.endswith("?"):
        violations.append("proposal must end with a question")
    return ValidationResult(passed=not violations, violations=violations)
