from __future__ import annotations

from dataclasses import dataclass, field

from .draft import draft_proposal
from .llm import LLMClient
from .models import DraftResult, Job, ScoreResult
from .models import Profile
from .score import score_job
from .settings import Config
from .validate import validate_draft


@dataclass(slots=True)
class AuthorOutcome:
    job: Job
    score: ScoreResult | None = None
    draft: DraftResult | None = None
    validated: bool = False
    needs_edit: bool = False
    dropped: bool = False
    error: str | None = None
    stage: str = "new"
    tokens_used: int = 0
    exhausted: bool = False
    notices: list[str] = field(default_factory=list)


def _merge(outcome: AuthorOutcome, notices: list[str]) -> None:
    for notice in notices:
        if notice not in outcome.notices:
            outcome.notices.append(notice)


def author_job(llm: LLMClient, profile: Profile, job: Job, config: Config,
               daily_used: int = 0) -> AuthorOutcome:
    outcome = AuthorOutcome(job=job)
    scored = score_job(llm, profile, job, config.llm.max_tokens_score)
    outcome.tokens_used += scored.tokens_used
    _merge(outcome, scored.notices)
    outcome.exhausted = scored.exhausted
    if scored.result is None:
        outcome.stage = "score_failed"
        outcome.error = scored.error
        return outcome
    outcome.score = scored.result
    if scored.result.score < config.min_score:
        outcome.stage = "below_threshold"
        return outcome
    spent = daily_used + outcome.tokens_used
    if spent >= int(config.llm.daily_token_limit * config.llm.daily_budget_stop_fraction):
        outcome.stage = "budget_paused"
        outcome.exhausted = True
        outcome.error = "daily token budget at 80%; drafting paused"
        return outcome

    drafted = draft_proposal(llm, profile, job, config.llm.max_tokens_draft)
    outcome.tokens_used += drafted.tokens_used
    _merge(outcome, drafted.notices)
    if drafted.result is None:
        outcome.stage = "draft_failed"
        outcome.error = drafted.error
        outcome.exhausted = drafted.exhausted
        return outcome
    outcome.draft = drafted.result
    first = validate_draft(outcome.draft, job, profile, config.validation)
    if first.passed:
        outcome.validated = True
        outcome.stage = "validated"
        return outcome

    repaired = draft_proposal(llm, profile, job, config.llm.max_tokens_draft, first.violations)
    outcome.tokens_used += repaired.tokens_used
    _merge(outcome, repaired.notices)
    if repaired.result is None:
        outcome.stage = "validation_failed"
        outcome.error = repaired.error or "regeneration failed"
        outcome.exhausted = repaired.exhausted
        outcome.draft.violations = first.violations
        return outcome
    outcome.draft = repaired.result
    second = validate_draft(outcome.draft, job, profile, config.validation)
    if second.passed:
        outcome.validated = True
        outcome.stage = "validated_after_repair"
        return outcome
    outcome.draft.violations = second.violations
    if config.validation.on_second_fail == "drop":
        outcome.dropped = True
        outcome.stage = "validation_dropped"
        outcome.error = "validation failed twice; draft dropped"
    else:
        outcome.needs_edit = True
        outcome.draft.needs_edit = True
        outcome.stage = "needs_edit"
    return outcome
