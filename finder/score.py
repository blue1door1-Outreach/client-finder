from __future__ import annotations

import re
from dataclasses import dataclass, field

from .llm import LLMClient
from .llm_types import LLMResult
from .models import Job, Profile, ScoreResult
from .prompts import SCORE_SCHEMA, score_prompt

_SCRIPT_RANGES = {
    "zh": r"[\u4e00-\u9fff]",
    "ja": r"[\u3040-\u30ff]",
    "ko": r"[\uac00-\ud7af]",
    "ar": r"[\u0600-\u06ff]",
    "ru": r"[\u0400-\u04ff]",
    "hi": r"[\u0900-\u097f]",
}
_STOPWORDS = {
    "es": {"para", "con", "experiencia", "buscamos", "desarrollador", "remoto", "empresa", "proyecto", "años"},
    "fr": {"nous", "recherchons", "avec", "expérience", "développeur", "projet", "équipe", "pour", "dans"},
    "de": {"wir", "suchen", "und", "mit", "erfahrung", "entwickler", "projekt", "team", "für", "sie"},
    "pt": {"procuramos", "com", "experiência", "desenvolvedor", "projeto", "equipe", "para", "remoto", "anos"},
    "it": {"cerchiamo", "con", "esperienza", "sviluppatore", "progetto", "team", "per", "remoto", "anni"},
}


@dataclass(slots=True)
class ScoreOutcome:
    result: ScoreResult | None = None
    error: str | None = None
    tokens_used: int = 0
    exhausted: bool = False
    notices: list[str] = field(default_factory=list)


def detect_language(text: str) -> str | None:
    letters = [char for char in text if char.isalpha()]
    if letters:
        for code, pattern in _SCRIPT_RANGES.items():
            count = len(re.findall(pattern, text))
            if count / len(letters) > 0.15:
                return code
    words = set(re.findall(r"[a-zà-ÿ]+", text.casefold()))
    scores = {code: len(words & stopwords) for code, stopwords in _STOPWORDS.items()}
    best = max(scores, key=lambda code: scores[code])
    return best if scores[best] >= 3 else None


def apply_language_penalty(result: ScoreResult, profile: Profile, job: Job) -> ScoreResult:
    hint = detect_language(f"{job.title}\n{job.desc}")
    if hint and hint not in profile.languages:
        result.score = min(result.score, 3)
        flag = f"non-English job ({hint})"
        if flag not in result.red_flags:
            result.red_flags.append(flag)
    return result


def score_job(llm: LLMClient, profile: Profile, job: Job, max_tokens: int = 300) -> ScoreOutcome:
    system, user = score_prompt(profile, job)
    reply: LLMResult = llm.complete_json(system, user, SCORE_SCHEMA, "job_score", max_tokens, 0.2)
    if not reply.ok or reply.data is None:
        return ScoreOutcome(error=reply.error, tokens_used=reply.tokens_used,
                            exhausted=reply.exhausted, notices=reply.notices)
    try:
        result = ScoreResult.from_dict(reply.data)
    except (TypeError, ValueError) as exc:
        return ScoreOutcome(error=f"invalid score JSON: {exc}", tokens_used=reply.tokens_used,
                            notices=reply.notices)
    if not 1 <= result.score <= 10:
        return ScoreOutcome(error="score outside 1-10", tokens_used=reply.tokens_used,
                            notices=reply.notices)
    result.matched_fact_ids = [item for item in result.matched_fact_ids if item in profile.fact_map]
    result = apply_language_penalty(result, profile, job)
    return ScoreOutcome(result=result, tokens_used=reply.tokens_used, notices=reply.notices)
