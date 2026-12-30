from __future__ import annotations

import time
from typing import Any, Callable

import requests

from .jsonparse import extract_json_object
from .llm_http import chat_request
from .llm_types import LLMResult, RawResult
from .settings import LLMConfig
from .util import truncate


class LLMClient:
    """Single Groq client: model fallback, budgets, retry-after, one JSON repair."""

    def __init__(self, cfg: LLMConfig, api_key: str, daily_used: int = 0,
                 session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.cfg = cfg
        self.api_key = api_key
        self.daily_used = max(0, daily_used)
        self.session = session or requests.Session()
        self.sleep = sleep
        self.tokens_used = 0
        self.remaining_tokens: int | None = None
        self.remaining_requests: int | None = None
        self.notices: list[str] = []

    def _budget_exhausted(self, system: str, user: str, max_tokens: int) -> bool:
        estimate = max(1, (len(system) + len(user)) // 4) + max_tokens
        if self.tokens_used + estimate > self.cfg.per_run_token_ceiling:
            return True
        return self.daily_used + self.tokens_used + estimate > self.cfg.daily_token_limit

    def _note(self, notice: str) -> None:
        if notice not in self.notices:
            self.notices.append(notice)

    def complete_json(self, system: str, user: str, schema: dict[str, Any],
                      schema_name: str, max_tokens: int, temperature: float = 0.5) -> LLMResult:
        start_tokens = self.tokens_used
        if not self.api_key:
            return LLMResult(False, error="GROQ_API_KEY is not configured", exhausted=True,
                             notices=["missing_groq_key"])
        if self._budget_exhausted(system, user, max_tokens):
            return LLMResult(False, error="LLM token budget exhausted", exhausted=True,
                             notices=["llm_budget_exhausted"])
        last = LLMResult(False, error="no models configured", exhausted=True)
        for model in self.cfg.model_chain:
            raw = self._call(model, system, user, schema, schema_name, max_tokens, temperature, True)
            if raw.status == 404:
                self._note(f"model_missing:{model}")
                last = LLMResult(False, error="model not found", status=404, model=model)
                continue
            if raw.status == 429 or raw.exhausted:
                self._note("llm_429")
                if raw.exhausted:
                    return LLMResult(False, error=raw.error or "daily limit reached", model=model,
                                     status=429, exhausted=True,
                                     tokens_used=self.tokens_used - start_tokens,
                                     notices=list(self.notices))
                last = LLMResult(False, error=raw.error or "rate limited", status=429, model=model)
                continue
            if raw.status != 200:
                last = LLMResult(False, error=raw.error or "request failed", status=raw.status, model=model)
                continue
            try:
                data = extract_json_object(raw.content)
            except ValueError as exc:
                data = self._repair(model, system, user, raw.content, schema, schema_name, max_tokens)
                if data is None:
                    return LLMResult(False, error=f"invalid JSON after repair: {exc}", model=model,
                                     tokens_used=self.tokens_used - start_tokens,
                                     notices=list(self.notices))
            return LLMResult(True, data=data, model=model,
                             tokens_used=self.tokens_used - start_tokens,
                             notices=list(self.notices))
        last.exhausted = True
        last.tokens_used = self.tokens_used - start_tokens
        last.notices = list(self.notices)
        return last

    def _repair(self, model: str, system: str, user: str, bad_content: str,
                schema: dict[str, Any], schema_name: str, max_tokens: int) -> dict[str, Any] | None:
        if self._budget_exhausted(system, bad_content, max_tokens):
            return None
        repair_user = (
            "Your previous output was not valid JSON. Return ONLY the corrected JSON object, "
            "with no prose or code fences.\n\nPrevious output:\n" + truncate(bad_content, 3000)
        )
        raw = self._call(model, system, repair_user, schema, schema_name, max_tokens, 0.1, True)
        if raw.status != 200:
            return None
        try:
            return extract_json_object(raw.content)
        except ValueError:
            return None

    def _call(self, model: str, system: str, user: str, schema: dict[str, Any],
              schema_name: str, max_tokens: int, temperature: float, structured: bool) -> RawResult:
        raw = self._request(model, system, user, schema, schema_name, max_tokens, temperature, structured)
        if raw.status == 400 and structured and any(
                word in raw.error.casefold() for word in ("response_format", "json_schema")):
            raw = self._request(model, system, user, schema, schema_name, max_tokens, temperature, False)
        if raw.status == 429 and 0 < raw.retry_after <= self.cfg.max_retry_wait_seconds:
            self.sleep(raw.retry_after)
            raw = self._request(model, system, user, schema, schema_name, max_tokens, temperature, structured)
        return raw

    def _request(self, model: str, system: str, user: str, schema: dict[str, Any],
                 schema_name: str, max_tokens: int, temperature: float, structured: bool) -> RawResult:
        if self._budget_exhausted(system, user, max_tokens):
            return RawResult(status=0, error="LLM token budget exhausted", exhausted=True)
        raw = chat_request(self.cfg, self.session, self.api_key, model, system, user,
                           schema, schema_name, max_tokens, temperature, structured)
        self.tokens_used += raw.tokens
        if raw.remaining_tokens is not None:
            self.remaining_tokens = raw.remaining_tokens
        if raw.remaining_requests is not None:
            self.remaining_requests = raw.remaining_requests
        return raw
