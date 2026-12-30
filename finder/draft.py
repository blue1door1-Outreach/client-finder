from __future__ import annotations

from dataclasses import dataclass, field

from .llm import LLMClient
from .llm_types import LLMResult
from .models import DraftResult, Job, Profile
from .prompts import DRAFT_SCHEMA, draft_prompt


@dataclass(slots=True)
class DraftOutcome:
    result: DraftResult | None = None
    error: str | None = None
    tokens_used: int = 0
    exhausted: bool = False
    notices: list[str] = field(default_factory=list)


def draft_proposal(llm: LLMClient, profile: Profile, job: Job, max_tokens: int = 700,
                   violations: list[str] | None = None) -> DraftOutcome:
    if not profile.facts:
        return DraftOutcome(error="profile has no verified facts; refusing to invent a proposal")
    system, user = draft_prompt(profile, job, violations)
    reply: LLMResult = llm.complete_json(system, user, DRAFT_SCHEMA, "proposal", max_tokens, 0.6)
    if not reply.ok or reply.data is None:
        return DraftOutcome(error=reply.error, tokens_used=reply.tokens_used,
                            exhausted=reply.exhausted, notices=reply.notices)
    try:
        draft = DraftResult.from_dict(reply.data)
    except (TypeError, ValueError) as exc:
        return DraftOutcome(error=f"invalid draft JSON: {exc}", tokens_used=reply.tokens_used,
                            notices=reply.notices)
    draft.proposal = draft.proposal.strip()
    draft.question = draft.question.strip()
    if not draft.proposal:
        return DraftOutcome(error="empty proposal", tokens_used=reply.tokens_used, notices=reply.notices)
    return DraftOutcome(result=draft, tokens_used=reply.tokens_used, notices=reply.notices)
