from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .metrics import (
    approval_rate, funnel, mtd_actions, pending_age_hours, tokens_today,
    validator_rate,
)
from .run_types import RunSummary
from .settings import Config
from .util import parse_datetime, to_iso


def local_now(config: Config, now: datetime) -> datetime:
    return now.astimezone(ZoneInfo(config.timezone))


def digest_due(config: Config, store: object, now: datetime) -> bool:
    local = local_now(config, now)
    if local.hour < config.metrics.digest_hour:
        return False
    last = parse_datetime(store.data.get("last_digest"))  # type: ignore[attr-defined]
    if last is None:
        return True
    return last.astimezone(local.tzinfo).date() < local.date()


def mark_digest(store: object, now: datetime) -> None:
    store.data["last_digest"] = to_iso(now)  # type: ignore[attr-defined]


def digest_stale(store: object, now: datetime, hours: int = 48) -> bool:
    last = parse_datetime(store.data.get("last_digest"))  # type: ignore[attr-defined]
    return last is not None and now - last > timedelta(hours=hours)


def _rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def render_digest(config: Config, store: object, now: datetime,
                  summary: RunSummary | None = None) -> str:
    data = funnel(store, now)  # type: ignore[arg-type]
    age = pending_age_hours(store, now)  # type: ignore[arg-type]
    daily = store.daily(now)  # type: ignore[attr-defined]
    queue = store.data.get("llm_queue", [])  # type: ignore[attr-defined]
    sources = []
    for name, health in sorted(store.source_health.items()):  # type: ignore[attr-defined]
        sources.append(
            f"{name} ok={health.get('success_streak', 0)} "
            f"fail={health.get('fail_streak', 0)} empty={health.get('empty_streak', 0)}"
        )
    lines = [
        f"Client Finder digest — {local_now(config, now):%Y-%m-%d} ({config.timezone})",
        f"Mode: {config.mode} | Paused: {'yes' if store.data.get('paused') else 'no'}",  # type: ignore[attr-defined]
        "Funnel: " + " -> ".join(f"{key} {data[key]}" for key in (
            "fetched", "deduped", "prefiltered", "scored", "threshold",
            "drafted", "validated", "sent",
        )),
        f"Decisions: approved {data['approved']}, rejected {data['rejected']}, "
        f"expired {data['expired']}",
        f"Ops: runs {daily.get('runs', 0)}, tokens {tokens_today(store, now)}/"
        f"{config.llm.daily_token_limit}, 429s {daily.get('llm_429', 0)}, "
        f"Actions {mtd_actions(store, now)}/{config.metrics.actions_monthly_minutes} min MTD",
        f"Pending: {len(store.pending)}"  # type: ignore[attr-defined]
        + (f" (oldest {age:.1f}h)" if age is not None else "")
        + f" | Queue: {len(queue)}",
        f"Rates: validator fail {_rate(validator_rate(store))}, "
        f"approval {_rate(approval_rate(store, config.metrics.approval_rate_window))}",
        "Sources: " + ("; ".join(sources) if sources else "none"),
    ]
    if summary is not None:
        lines.append(
            f"This run: {summary.seconds:.1f}s, fetched {summary.fetched}, "
            f"cards {summary.cards}, queued {summary.queued}"
        )
    errors = summary.errors[-3:] if summary and summary.errors else []
    if errors:
        lines.append("Errors: " + "; ".join(errors))
    return "\n".join(lines)
