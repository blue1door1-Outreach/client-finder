from __future__ import annotations

import re
from typing import Any, Mapping

from .settings import (
    ConfigError, EmailConfig, LLMConfig, LLMProvider, MetricsConfig, PrefilterConfig,
    SourceConfig, TelegramConfig, ValidationConfig,
)

_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _env_name(value: Any, default: str, name: str) -> str:
    text = str(value or default).strip()
    if not _ENV_NAME.match(text):
        raise ConfigError(f"{name} must be an environment variable name")
    return text


def to_int(value: Any, name: str, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if minimum is not None and number < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ConfigError(f"{name} must be <= {maximum}")
    return number


def to_fraction(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number") from exc
    if not 0.0 <= number <= 1.0:
        raise ConfigError(f"{name} must be between 0 and 1")
    return number


def make_source(name: str, data: Mapping[str, Any]) -> SourceConfig:
    url = str(data.get("url", ""))
    if not url.startswith("https://"):
        raise ConfigError(f"sources.{name}.url must be https")
    return SourceConfig(
        name=name,
        enabled=bool(data.get("enabled", True)),
        url=url,
        min_interval_minutes=to_int(data.get("min_interval_minutes", 60), f"sources.{name}.min_interval_minutes", 0),
        timeout_seconds=to_int(data.get("timeout_seconds", 15), f"sources.{name}.timeout_seconds", 1, 15),
        backoff_minutes=to_int(data.get("backoff_minutes", 60), f"sources.{name}.backoff_minutes", 1),
        label=str(data.get("label", name)),
    )


def make_prefilter(data: Mapping[str, Any]) -> PrefilterConfig:
    return PrefilterConfig(
        include_keywords=tuple(str(v).casefold() for v in data.get("include_keywords") or []),
        exclude_keywords=tuple(str(v).casefold() for v in data.get("exclude_keywords") or []),
        min_desc_chars=to_int(data.get("min_desc_chars", 180), "prefilter.min_desc_chars", 0),
        max_age_days=to_int(data.get("max_age_days", 14), "prefilter.max_age_days", 1, 365),
    )


def make_llm(data: Mapping[str, Any]) -> LLMConfig:
    models = tuple(str(model) for model in data.get("model_chain") or [] if str(model).strip())
    if not models:
        raise ConfigError("llm.model_chain must not be empty")
    fallback = None
    fallback_raw = data.get("fallback")
    if isinstance(fallback_raw, Mapping) and fallback_raw:
        fallback_models = tuple(str(model) for model in fallback_raw.get("model_chain") or []
                                if str(model).strip())
        if not fallback_models:
            raise ConfigError("llm.fallback.model_chain must not be empty")
        fallback = LLMProvider(
            base_url=str(fallback_raw.get("base_url", "https://api.groq.com/openai/v1")).rstrip("/"),
            api_key_env=_env_name(fallback_raw.get("api_key_env"), "GROQ_API_KEY", "llm.fallback.api_key_env"),
            model_chain=fallback_models,
        )
    return LLMConfig(
        base_url=str(data.get("base_url", "https://api.groq.com/openai/v1")).rstrip("/"),
        model_chain=models,
        reasoning_effort=str(data.get("reasoning_effort", "low")),
        max_tokens_score=to_int(data.get("max_tokens_score", 300), "llm.max_tokens_score", 50, 2000),
        max_tokens_draft=to_int(data.get("max_tokens_draft", 700), "llm.max_tokens_draft", 100, 4000),
        max_output_chars=to_int(data.get("max_output_chars", 12000), "llm.max_output_chars", 1000, 100000),
        per_run_token_ceiling=to_int(data.get("per_run_token_ceiling", 12000), "llm.per_run_token_ceiling", 500),
        daily_token_limit=to_int(data.get("daily_token_limit", 200000), "llm.daily_token_limit", 1000),
        daily_budget_stop_fraction=to_fraction(data.get("daily_budget_stop_fraction", 0.8), "llm.daily_budget_stop_fraction"),
        request_timeout_seconds=to_int(data.get("request_timeout_seconds", 20), "llm.request_timeout_seconds", 3, 30),
        max_retry_wait_seconds=to_int(data.get("max_retry_wait_seconds", 8), "llm.max_retry_wait_seconds", 0, 30),
        check_models_on_startup=bool(data.get("check_models_on_startup", True)),
        api_key_env=_env_name(data.get("api_key_env"), "GROQ_API_KEY", "llm.api_key_env"),
        fallback=fallback,
    )


def make_telegram(data: Mapping[str, Any]) -> TelegramConfig:
    return TelegramConfig(
        enabled=bool(data.get("enabled", True)),
        allowed_updates=tuple(str(v) for v in data.get("allowed_updates") or ["message", "callback_query"]),
        pending_ttl_hours=to_int(data.get("pending_ttl_hours", 72), "telegram.pending_ttl_hours", 1, 168),
        max_message_chars=to_int(data.get("max_message_chars", 4096), "telegram.max_message_chars", 100, 4096),
        poll_timeout_seconds=to_int(data.get("poll_timeout_seconds", 0), "telegram.poll_timeout_seconds", 0, 50),
    )


def make_email(data: Mapping[str, Any]) -> EmailConfig:
    return EmailConfig(
        enabled=bool(data.get("enabled", False)),
        smtp_host=str(data.get("smtp_host", "smtp.gmail.com")),
        smtp_port=to_int(data.get("smtp_port", 465), "email.smtp_port", 1, 65535),
        timeout_seconds=to_int(data.get("timeout_seconds", 15), "email.timeout_seconds", 3, 30),
        subject_prefix=str(data.get("subject_prefix", "Application:")),
        blocklist=tuple(str(v).casefold() for v in data.get("blocklist") or []),
    )


def make_validation(data: Mapping[str, Any]) -> ValidationConfig:
    policy = str(data.get("on_second_fail", "needs_edit"))
    if policy not in {"needs_edit", "drop"}:
        raise ConfigError("validation.on_second_fail must be needs_edit or drop")
    return ValidationConfig(
        on_second_fail=policy,
        word_min=to_int(data.get("word_min", 120), "validation.word_min", 10, 1000),
        word_max=to_int(data.get("word_max", 170), "validation.word_max", 20, 1500),
        banned_phrases=tuple(str(v).casefold() for v in data.get("banned_phrases") or []),
    )


def make_metrics(data: Mapping[str, Any]) -> MetricsConfig:
    return MetricsConfig(
        digest_hour=to_int(data.get("digest_hour", 9), "metrics.digest_hour", 0, 23),
        actions_monthly_minutes=to_int(data.get("actions_monthly_minutes", 2000), "metrics.actions_monthly_minutes", 1),
        source_fail_alert_after=to_int(data.get("source_fail_alert_after", 3), "metrics.source_fail_alert_after", 1),
        source_empty_alert_after=to_int(data.get("source_empty_alert_after", 3), "metrics.source_empty_alert_after", 1),
        tpd_alert_fraction=to_fraction(data.get("tpd_alert_fraction", 0.8), "metrics.tpd_alert_fraction"),
        actions_alert_fraction=to_fraction(data.get("actions_alert_fraction", 0.8), "metrics.actions_alert_fraction"),
        validator_fail_alert_fraction=to_fraction(data.get("validator_fail_alert_fraction", 0.3), "metrics.validator_fail_alert_fraction"),
        approval_rate_alert_fraction=to_fraction(data.get("approval_rate_alert_fraction", 0.15), "metrics.approval_rate_alert_fraction"),
        approval_rate_window=to_int(data.get("approval_rate_window", 30), "metrics.approval_rate_window", 5, 100),
    )
