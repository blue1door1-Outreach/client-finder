from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class RunSummary:
    mode: str
    fetched: int = 0
    deduped: int = 0
    kept: int = 0
    scored: int = 0
    threshold: int = 0
    drafted: int = 0
    validated: int = 0
    cards: int = 0
    queued: int = 0
    llm_exhausted: bool = False
    errors: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    started: str = ""
    seconds: float = 0.0
    token_total: int = 0

    def error(self, message: str) -> None:
        if message not in self.errors:
            self.errors.append(message)
