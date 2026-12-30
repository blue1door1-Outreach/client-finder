from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .util import parse_datetime, to_iso, utcnow

FUNNEL_KEYS = (
    "fetched", "deduped", "prefiltered", "scored", "threshold", "drafted",
    "validated", "sent", "approved", "rejected", "expired",
)


@dataclass(slots=True)
class RunRecord:
    started: str
    finished: str
    mode: str
    seconds: float
    counters: dict[str, int]
    tokens: int
    cards: int
    queue: int
    pending: int
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "started": self.started,
            "finished": self.finished,
            "mode": self.mode,
            "seconds": self.seconds,
            "counters": self.counters,
            "tokens": self.tokens,
            "cards": self.cards,
            "queue": self.queue,
            "pending": self.pending,
            "errors": self.errors,
        }


def funnel(store: Any, now: datetime | None = None) -> dict[str, int]:
    daily = store.daily(now)
    return {key: int(daily.get(key, 0)) for key in FUNNEL_KEYS}


def mtd_actions(store: Any, now: datetime | None = None) -> int:
    month = (now or utcnow()).astimezone(timezone.utc).strftime("%Y-%m")
    daily = store.data.get("metrics", {}).get("daily", {})
    total = 0
    for key, values in daily.items():
        if key.startswith(month) and isinstance(values, dict):
            total += int(values.get("actions_minutes", 0))
    return total


def tokens_today(store: Any, now: datetime | None = None) -> int:
    return int(store.daily(now).get("tokens", 0))


def pending_age_hours(store: Any, now: datetime | None = None) -> float | None:
    stamp = now or utcnow()
    ages: list[float] = []
    for item in store.pending.values():
        created = parse_datetime(item.get("created")) if isinstance(item, dict) else None
        if created is not None:
            ages.append(max(0.0, (stamp - created).total_seconds() / 3600))
    return max(ages) if ages else None


def validator_rate(store: Any, window: int = 30, minimum: int = 5) -> float | None:
    recent = store.data.get("metrics", {}).get("recent_validations", [])
    sample = recent[-window:] if isinstance(recent, list) else []
    if len(sample) < minimum:
        return None
    failures = sum(1 for item in sample
                   if isinstance(item, dict) and not item.get("passed"))
    return failures / len(sample)


def approval_rate(store: Any, window: int = 30) -> float | None:
    recent = store.data.get("metrics", {}).get("recent_decisions", [])
    decided = [item for item in recent
               if isinstance(item, dict) and item.get("status") in {"approved", "rejected"}]
    if len(decided) < window:
        return None
    sample = decided[-window:]
    return sum(1 for item in sample if item.get("status") == "approved") / window


def record_validation(store: Any, passed: bool, now: datetime | None = None) -> None:
    stamp = now or utcnow()
    store.bump("validator_attempts", 1, stamp)
    if not passed:
        store.bump("validator_fail", 1, stamp)
    recent = store.data.setdefault("metrics", {}).setdefault("recent_validations", [])
    recent.append({"passed": bool(passed), "ts": to_iso(stamp)})
    del recent[:-100]


def runs_path(state_path: str | Path) -> Path:
    return Path(state_path).with_name("runs.jsonl")


def write_run(path: str | Path, record: RunRecord) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def action_minutes(seconds: float) -> int:
    return max(1, math.ceil(seconds / 60)) if seconds > 0 else 1
