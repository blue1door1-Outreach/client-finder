from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from .config_sections import (
    make_email, make_llm, make_metrics, make_prefilter, make_source,
    make_telegram, make_validation, to_int,
)
from .settings import Config, ConfigError, MODES, Secrets

__all__ = ["Config", "ConfigError", "MODES", "Secrets", "load_config"]


def _chat_id(raw: str) -> int:
    text = str(raw).strip()
    if not text:
        return 0
    try:
        return int(text)
    except (TypeError, ValueError) as exc:
        raise ConfigError("TELEGRAM_CHAT_ID must be numeric") from exc


def _mode(raw: Mapping[str, Any], env: Mapping[str, str], override: str | None) -> str:
    mode = (override or env.get("FINDER_MODE") or raw.get("mode") or "DRY_RUN").upper()
    if mode not in MODES:
        raise ConfigError(f"mode must be one of {MODES}")
    return mode


def _identity(raw: Mapping[str, Any]) -> tuple[str, str]:
    contact_url = str(raw.get("contact_url", ""))
    user_agent = str(raw.get("user_agent", ""))
    if not contact_url.startswith("https://") or contact_url not in user_agent:
        raise ConfigError("user_agent must contain an https contact_url")
    return contact_url, user_agent


def load_config(path: str | Path = "config.yaml", env: Mapping[str, str] | None = None,
                mode_override: str | None = None) -> Config:
    environ = os.environ if env is None else env
    config_path = Path(path)
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) if config_path.exists() else None
    if not isinstance(raw, dict):
        raise ConfigError(f"config file missing or invalid: {path}")
    mode = _mode(raw, environ, mode_override)
    timezone = str(raw.get("timezone", "UTC"))
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"unknown timezone: {timezone}") from exc
    contact_url, user_agent = _identity(raw)

    sources_raw = raw.get("sources") or {}
    if not isinstance(sources_raw, dict):
        raise ConfigError("sources must be a mapping")
    sources = {
        name: make_source(name, value)
        for name, value in sources_raw.items()
        if isinstance(value, dict)
    }
    email = make_email(raw.get("email") or {})
    llm = make_llm(raw.get("llm") or {})
    llm_key = environ.get(llm.api_key_env, "").strip()
    if not llm_key and llm.fallback is not None:
        fallback_key = environ.get(llm.fallback.api_key_env, "").strip()
        if fallback_key:
            llm = replace(llm, base_url=llm.fallback.base_url, model_chain=llm.fallback.model_chain,
                          api_key_env=llm.fallback.api_key_env)
            llm_key = fallback_key
    if llm_key:
        llm = replace(llm, fallback=None)
    secrets = Secrets(
        llm_api_key=llm_key,
        telegram_bot_token=environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=_chat_id(environ.get("TELEGRAM_CHAT_ID", "0")),
        smtp_user=environ.get("SMTP_USER", "").strip(),
        smtp_password=environ.get("SMTP_APP_PASSWORD", "").strip(),
    )
    missing = secrets.missing(mode, email.enabled)
    if missing:
        raise ConfigError("missing required environment variables: " + ", ".join(missing))

    validation = make_validation(raw.get("validation") or {})
    if validation.word_min >= validation.word_max:
        raise ConfigError("validation.word_min must be less than word_max")
    return Config(
        mode=mode,
        timezone=timezone,
        max_drafts_per_run=to_int(raw.get("max_drafts_per_run", 3), "max_drafts_per_run", 0, 20),
        min_score=to_int(raw.get("min_score", 6), "min_score", 1, 10),
        max_run_seconds=to_int(raw.get("max_run_seconds", 85), "max_run_seconds", 10, 89),
        max_desc_chars=to_int(raw.get("max_desc_chars", 6000), "max_desc_chars", 200, 20000),
        state_path=Path(raw.get("state_path", "state.json")),
        state_branch=str(raw.get("state_branch", "state")),
        seen_retention_days=to_int(raw.get("seen_retention_days", 45), "seen_retention_days", 1, 365),
        user_agent=user_agent,
        contact_url=contact_url,
        sources=sources,
        prefilter=make_prefilter(raw.get("prefilter") or {}),
        llm=llm,
        telegram=make_telegram(raw.get("telegram") or {}),
        email=email,
        validation=validation,
        metrics=make_metrics(raw.get("metrics") or {}),
        secrets=secrets,
    )
