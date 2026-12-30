from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .artifacts import DraftResult, ScoreResult


@dataclass(slots=True)
class Job:
    id: str
    source: str
    title: str
    desc: str
    url: str
    fingerprint: str
    company: str | None = None
    posted_at: str | None = None
    contact_email: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "title": self.title,
            "company": self.company,
            "desc": self.desc,
            "url": self.url,
            "posted_at": self.posted_at,
            "contact_email": self.contact_email,
            "fingerprint": self.fingerprint,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Job":
        return cls(
            id=str(data.get("id", "")),
            source=str(data.get("source", "")),
            title=str(data.get("title", "")),
            desc=str(data.get("desc", "")),
            url=str(data.get("url", "")),
            fingerprint=str(data.get("fingerprint", "")),
            company=data.get("company"),
            posted_at=data.get("posted_at"),
            contact_email=data.get("contact_email"),
        )


@dataclass(slots=True)
class FetchResult:
    jobs: list[Job] = field(default_factory=list)
    error: str | None = None
    skipped: bool = False


@dataclass(slots=True)
class Fact:
    id: str
    type: str
    text: str
    numbers: list[str] = field(default_factory=list)

    def summary(self, limit: int = 160) -> str:
        text = self.text if len(self.text) <= limit else self.text[: limit - 1].rstrip() + "…"
        return f"{self.id} ({self.type}): {text}"


@dataclass(slots=True)
class Profile:
    identity: dict[str, Any]
    rules: list[str] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)

    @property
    def name(self) -> str:
        return str(self.identity.get("name", ""))

    @property
    def email(self) -> str:
        return str(self.identity.get("email", "")).lower()

    @property
    def skills(self) -> list[str]:
        values = self.identity.get("skills") or []
        return [str(value).strip() for value in values if str(value).strip()]

    @property
    def languages(self) -> list[str]:
        values = self.identity.get("languages") or ["en"]
        return [str(value).strip().casefold() for value in values if str(value).strip()]

    @property
    def links(self) -> list[str]:
        values = self.identity.get("links") or []
        return [str(value).strip() for value in values if str(value).strip()]

    @property
    def fact_map(self) -> dict[str, Fact]:
        return {fact.id: fact for fact in self.facts}

    @property
    def employer_ledger(self) -> list[str]:
        return [fact.text for fact in self.facts if fact.type.casefold() == "employer"]

    def scorer_summary(self, max_facts: int = 20) -> str:
        lines = [f"Name: {self.name}", f"Headline: {self.identity.get('headline', '')}"]
        if self.skills:
            lines.append("Skills: " + ", ".join(self.skills))
        lines.append("Facts:")
        lines.extend(f"- {fact.summary()}" for fact in self.facts[:max_facts])
        return "\n".join(lines)


__all__ = ["DraftResult", "Fact", "FetchResult", "Job", "Profile", "ScoreResult"]
