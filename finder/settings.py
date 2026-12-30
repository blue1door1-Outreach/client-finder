from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

MODES = ("DRY_RUN", "SEED", "LIVE")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SourceConfig:
    name: str
    enabled: bool
    url: str
    min_interval_minutes: int
    timeout_seconds: int
    backoff_minutes: int
    label: str


@dataclass(frozen=True, slots=True)
class PrefilterConfig:
    include_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    min_desc_chars: int = 180
    max_age_days: int = 14


@dataclass(frozen=True, slots=True)
class LLMProvider:
    base_url: str
    api_key_env: str
    model_chain: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LLMConfig:
    base_url: str
    model_chain: tuple[str, ...]
    reasoning_effort: str = "low"
    max_tokens_score: int = 300
    max_tokens_draft: int = 700
    max_output_chars: int = 12000
    per_run_token_ceiling: int = 12000
    daily_token_limit: int = 200000
    daily_budget_stop_fraction: float = 0.8
    request_timeout_seconds: int = 20
    max_retry_wait_seconds: int = 8
    check_models_on_startup: bool = True
    api_key_env: str = "GROQ_API_KEY"
    fallback: LLMProvider | None = None


@dataclass(frozen=True, slots=True)
class TelegramConfig:
    enabled: bool = True
    allowed_updates: tuple[str, ...] = ("message", "callback_query")
    pending_ttl_hours: int = 72
    max_message_chars: int = 4096
    poll_timeout_seconds: int = 0


@dataclass(frozen=True, slots=True)
class EmailConfig:
    enabled: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    timeout_seconds: int = 15
    subject_prefix: str = "Application:"
    blocklist: tuple[str, ...] = ("noreply@", "no-reply@", "donotreply@")


@dataclass(frozen=True, slots=True)
class ValidationConfig:
    on_second_fail: str = "needs_edit"
    word_min: int = 120
    word_max: int = 170
    banned_phrases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MetricsConfig:
    digest_hour: int = 9
    actions_monthly_minutes: int = 2000
    source_fail_alert_after: int = 3
    source_empty_alert_after: int = 3
    tpd_alert_fraction: float = 0.8
    actions_alert_fraction: float = 0.8
    validator_fail_alert_fraction: float = 0.3
    approval_rate_alert_fraction: float = 0.15
    approval_rate_window: int = 30


@dataclass(frozen=True, slots=True)
class Secrets:
    llm_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: int = 0
    smtp_user: str = ""
    smtp_password: str = ""

    def all_values(self) -> tuple[str, ...]:
        return (self.llm_api_key, self.telegram_bot_token, self.smtp_password)

    def missing(self, mode: str, email_enabled: bool) -> list[str]:
        missing: list[str] = []
        if mode == "LIVE":
            if not self.telegram_bot_token:
                missing.append("TELEGRAM_BOT_TOKEN")
            if not self.telegram_chat_id:
                missing.append("TELEGRAM_CHAT_ID")
        if email_enabled:
            if not self.smtp_user:
                missing.append("SMTP_USER")
            if not self.smtp_password:
                missing.append("SMTP_APP_PASSWORD")
        return missing


@dataclass(frozen=True, slots=True)
class Config:
    mode: str
    timezone: str
    max_drafts_per_run: int
    min_score: int
    max_run_seconds: int
    max_desc_chars: int
    state_path: Path
    state_branch: str
    seen_retention_days: int
    user_agent: str
    contact_url: str
    sources: Mapping[str, SourceConfig]
    prefilter: PrefilterConfig
    llm: LLMConfig
    telegram: TelegramConfig
    email: EmailConfig
    validation: ValidationConfig
    metrics: MetricsConfig
    secrets: Secrets = field(repr=False)

    def source_list(self) -> list[SourceConfig]:
        return [source for source in self.sources.values() if source.enabled]
