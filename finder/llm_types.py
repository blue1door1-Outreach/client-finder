from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class LLMResult:
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None
    tokens_used: int = 0
    model: str = ""
    status: int | None = None
    exhausted: bool = False
    notices: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RawResult:
    status: int
    content: str = ""
    tokens: int = 0
    error: str = ""
    retry_after: float = 0.0
    exhausted: bool = False
    remaining_tokens: int | None = None
    remaining_requests: int | None = None
