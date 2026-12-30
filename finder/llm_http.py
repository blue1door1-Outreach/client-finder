from __future__ import annotations

from typing import Any

import requests

from .llm_types import RawResult
from .settings import LLMConfig
from .util import redact


def _int_header(headers: Any, name: str) -> int | None:
    value = headers.get(name) if headers is not None else None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def chat_request(cfg: LLMConfig, session: requests.Session, api_key: str, model: str,
                 system: str, user: str, schema: dict[str, Any], schema_name: str,
                 max_tokens: int, temperature: float, structured: bool,
                 compat: frozenset[str] = frozenset()) -> RawResult:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
    }
    payload["max_tokens" if "max_tokens" in compat else "max_completion_tokens"] = max_tokens
    if cfg.reasoning_effort and "no_reasoning" not in compat:
        payload["reasoning_effort"] = cfg.reasoning_effort
    if structured:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        }
    else:
        payload["response_format"] = {"type": "json_object"}
        payload["messages"][0]["content"] += "\nReturn only a valid JSON object matching the requested shape."
    try:
        response = session.post(
            f"{cfg.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=cfg.request_timeout_seconds,
        )
    except requests.RequestException as exc:
        return RawResult(status=0, error=redact(f"{type(exc).__name__}: {exc}", [api_key]))
    remaining_tokens = _int_header(response.headers, "x-ratelimit-remaining-tokens")
    remaining_requests = _int_header(response.headers, "x-ratelimit-remaining-requests")
    try:
        body = response.json()
    except ValueError:
        body = {}
    usage = body.get("usage") if isinstance(body, dict) else None
    tokens = int(usage.get("total_tokens") or 0) if isinstance(usage, dict) else 0
    if response.status_code == 200:
        try:
            content = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            return RawResult(status=200, error="missing choices", tokens=tokens,
                             remaining_tokens=remaining_tokens, remaining_requests=remaining_requests)
        return RawResult(status=200, content=str(content), tokens=tokens,
                         remaining_tokens=remaining_tokens, remaining_requests=remaining_requests)
    error_obj = body.get("error") if isinstance(body, dict) else None
    message = error_obj.get("message") if isinstance(error_obj, dict) else response.text[:300]
    error = redact(str(message or f"HTTP {response.status_code}"), [api_key])
    raw_retry = response.headers.get("retry-after")
    if raw_retry is None and isinstance(error_obj, dict):
        raw_retry = error_obj.get("retry_after")
    try:
        retry_after = float(raw_retry or 0)
    except (TypeError, ValueError):
        retry_after = 0.0
    lowered = error.casefold()
    exhausted = "per day" in lowered or "daily" in lowered or remaining_requests == 0 or remaining_tokens == 0
    return RawResult(
        status=response.status_code,
        error=error,
        tokens=tokens,
        retry_after=retry_after,
        exhausted=exhausted,
        remaining_tokens=remaining_tokens,
        remaining_requests=remaining_requests,
    )
