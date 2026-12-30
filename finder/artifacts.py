from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ScoreResult:
    score: int
    red_flags: list[str] = field(default_factory=list)
    matched_fact_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"score": self.score, "red_flags": self.red_flags, "matched_fact_ids": self.matched_fact_ids}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScoreResult":
        flags = data.get("red_flags") if isinstance(data.get("red_flags"), list) else []
        matched = data.get("matched_fact_ids") if isinstance(data.get("matched_fact_ids"), list) else []
        return cls(
            score=int(data.get("score", 0)),
            red_flags=[str(value)[:300] for value in flags][:8],
            matched_fact_ids=[str(value) for value in matched][:10],
        )


@dataclass(slots=True)
class DraftResult:
    proposal: str
    used_fact_ids: list[str] = field(default_factory=list)
    question: str = ""
    needs_edit: bool = False
    violations: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        question = self.question.strip()
        proposal = self.proposal.strip()
        return f"{proposal}\n\n{question}" if question and question not in proposal else proposal

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal": self.proposal,
            "used_fact_ids": self.used_fact_ids,
            "question": self.question,
            "needs_edit": self.needs_edit,
            "violations": self.violations,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DraftResult":
        used = data.get("used_fact_ids") if isinstance(data.get("used_fact_ids"), list) else []
        violations = data.get("violations") if isinstance(data.get("violations"), list) else []
        return cls(
            proposal=str(data.get("proposal", "")),
            used_fact_ids=[str(value) for value in used][:4],
            question=str(data.get("question", "")),
            needs_edit=bool(data.get("needs_edit", False)),
            violations=[str(value) for value in violations][:12],
        )
