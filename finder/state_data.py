from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .util import parse_datetime, to_iso

CURRENT_SCHEMA = 1


def default_state(now: datetime | None = None) -> dict[str, Any]:
    stamp = to_iso(now or datetime.now(timezone.utc))
    return {
        "schema_version": CURRENT_SCHEMA,
        "seen": {},
        "pending": {},
        "handled": {},
        "approval_outbox": {},
        "tg_offset": 0,
        "source_health": {},
        "metrics": {"daily": {}, "recent_decisions": [], "recent_validations": [],
                     "alerts": {}},
        "llm_queue": [],
        "paused": False,
        "awaiting_draft": False,
        "last_digest": None,
        "last_run_at": None,
        "last_good_backup": stamp,
    }


def migrate_state(data: dict[str, Any]) -> dict[str, Any]:
    """Fill missing keys from older schemas in place and return the same dict."""
    try:
        version = int(data.get("schema_version", 0))
    except (TypeError, ValueError):
        version = 0
    if version > CURRENT_SCHEMA:
        raise ValueError(f"state schema {version} is newer than supported {CURRENT_SCHEMA}")
    base = default_state()
    for key, value in base.items():
        data.setdefault(key, value)
    metrics = data.get("metrics")
    if not isinstance(metrics, dict):
        metrics = {}
        data["metrics"] = metrics
    metrics.setdefault("daily", {})
    metrics.setdefault("recent_decisions", [])
    metrics.setdefault("recent_validations", [])
    metrics.setdefault("alerts", {})
    for key in ("seen", "pending", "handled", "source_health", "approval_outbox"):
        if not isinstance(data[key], dict):
            data[key] = {}
    for key in ("llm_queue",):
        if not isinstance(data[key], list):
            data[key] = []
    data["schema_version"] = CURRENT_SCHEMA
    return data


def backup_path(path: Path) -> Path:
    return path.with_name(path.stem + ".backup.json")


def corrupt_path(path: Path, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    return path.with_name(f"{path.name}.corrupt-{stamp}")


def prune_seen(seen: dict[str, Any], now: datetime, retention_days: int) -> int:
    cutoff = now - timedelta(days=retention_days)
    remove = [key for key, value in seen.items() if (parse_datetime(value) or cutoff) < cutoff]
    for key in remove:
        seen.pop(key, None)
    return len(remove)


def prune_handled(handled: dict[str, Any], now: datetime, retention_days: int = 7) -> int:
    cutoff = now - timedelta(days=retention_days)
    remove = [key for key, value in handled.items() if (parse_datetime(value) or cutoff) < cutoff]
    for key in remove:
        handled.pop(key, None)
    return len(remove)
