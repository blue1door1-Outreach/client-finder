from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable

from .digest import digest_stale
from .metrics import approval_rate, mtd_actions, tokens_today, validator_rate
from .settings import Config
from .util import parse_datetime, to_iso


def alert_once(store: Any, notifier: Any, key: str, message: str,
               now: datetime, cooldown_hours: int = 24) -> bool:
    alerts = store.data.setdefault("metrics", {}).setdefault("alerts", {})
    last = parse_datetime(alerts.get(key))
    if last is not None and now - last < timedelta(hours=cooldown_hours):
        return False
    result = notifier.send_text(message)
    if not getattr(result, "ok", False):
        return False
    alerts[key] = to_iso(now)
    store.save(now)
    return True


def evaluate(store: Any, config: Config, notifier: Any, now: datetime,
             llm_exhausted: bool = False, notices: Iterable[str] = (),
             state_error: str | None = None) -> list[str]:
    sent: list[str] = []

    def emit(key: str, message: str) -> None:
        if alert_once(store, notifier, key, message, now):
            sent.append(key)

    for name, health in sorted(store.source_health.items()):
        failed = int(health.get("fail_streak", 0))
        empty = int(health.get("empty_streak", 0))
        if failed >= config.metrics.source_fail_alert_after:
            emit(f"source_fail:{name}",
                 f"Source {name} is failing: {failed} consecutive runs. "
                 f"Last error: {health.get('last_error') or 'unknown'}")
        if empty >= config.metrics.source_empty_alert_after:
            emit(f"source_empty:{name}",
                 f"Source {name} returned no jobs for {empty} healthy runs; check the feed.")

    tokens = tokens_today(store, now)
    if tokens >= int(config.llm.daily_token_limit * config.metrics.tpd_alert_fraction):
        emit("tpd_80", f"LLM tokens today: {tokens}/{config.llm.daily_token_limit} "
                       f"(at or above {config.metrics.tpd_alert_fraction:.0%}).")

    minutes = mtd_actions(store, now)
    if minutes >= int(config.metrics.actions_monthly_minutes * config.metrics.actions_alert_fraction):
        emit("actions_80", f"GitHub Actions: {minutes}/"
                          f"{config.metrics.actions_monthly_minutes} minutes this month.")

    failures = validator_rate(store)
    if failures is not None and failures > config.metrics.validator_fail_alert_fraction:
        emit("validator_fail", f"Validator failure rate is {failures:.0%}; tune the prompt or facts.")

    approvals = approval_rate(store, config.metrics.approval_rate_window)
    if approvals is not None and approvals < config.metrics.approval_rate_alert_fraction:
        emit("approval_low", f"Approval rate is {approvals:.0%} over the last "
                             f"{config.metrics.approval_rate_window} decisions; tune the prefilter.")

    if digest_stale(store, now):
        emit("digest_stale", "No digest for over 48h; check the workflow or schedule.")

    if llm_exhausted:
        emit("llm_unavailable", "The LLM provider is unavailable or out of budget. Jobs were queued; "
                                "no draft was invented.")

    if state_error:
        emit("state_recovered", f"State problem: {state_error}. A backup may have been restored.")

    for notice in notices:
        if notice.startswith("model_missing:"):
            model = notice.split(":", 1)[1]
            emit(f"model_missing:{model}", f"LLM model {model} returned 404; using the fallback.")
    return sent
