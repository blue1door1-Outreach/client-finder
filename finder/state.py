from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .state_data import (
    CURRENT_SCHEMA, backup_path, corrupt_path, default_state, migrate_state,
    prune_handled, prune_seen,
)
from .util import atomic_write_text, to_iso, utcnow

__all__ = ["CURRENT_SCHEMA", "StateStore"]


class StateStore:
    """JSON state with atomic writes and last-good-backup recovery."""

    def __init__(self, path: str | Path, now: datetime | None = None) -> None:
        self.path = Path(path)
        self.restored_from_backup = False
        self.load_error: str | None = None
        self.data = self._load(now or utcnow())

    def _load(self, now: datetime) -> dict[str, Any]:
        if not self.path.exists():
            return default_state(now)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("state root is not an object")
            return migrate_state(data)
        except (OSError, ValueError, TypeError) as exc:
            self.load_error = f"state unreadable: {type(exc).__name__}"
            try:
                self.path.replace(corrupt_path(self.path, now))
            except OSError:
                pass
            backup = backup_path(self.path)
            try:
                data = json.loads(backup.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("backup root is not an object")
                self.restored_from_backup = True
                self.load_error += "; backup restored"
                return migrate_state(data)
            except (OSError, ValueError, TypeError):
                self.restored_from_backup = True
                self.load_error += "; no valid backup, defaults used"
                return default_state(now)

    @property
    def seen(self) -> dict[str, str]:
        return self.data.setdefault("seen", {})

    @property
    def pending(self) -> dict[str, dict[str, Any]]:
        return self.data.setdefault("pending", {})

    @property
    def handled(self) -> dict[str, str]:
        return self.data.setdefault("handled", {})

    @property
    def source_health(self) -> dict[str, dict[str, Any]]:
        return self.data.setdefault("source_health", {})

    def is_seen(self, value: str) -> bool:
        return value in self.seen

    def mark_seen(self, fingerprint: str, now: datetime | None = None) -> None:
        self.seen[fingerprint] = to_iso(now or utcnow())

    def health(self, source: str) -> dict[str, Any]:
        health = self.source_health.setdefault(source, {})
        health.setdefault("fail_streak", 0)
        health.setdefault("success_streak", 0)
        health.setdefault("empty_streak", 0)
        health.setdefault("last_error", None)
        health.setdefault("last_fetch", None)
        health.setdefault("last_success", None)
        health.setdefault("degraded_until", None)
        return health

    def put_pending(self, job: dict[str, Any], draft: dict[str, Any],
                    score: dict[str, Any], status: str = "sending",
                    now: datetime | None = None) -> None:
        stamp = to_iso(now or utcnow())
        job_id = str(job.get("id", ""))
        self.pending[job_id] = {
            "job": job,
            "draft": draft,
            "score": score,
            "status": status,
            "created": stamp,
            "tg_message_id": None,
            "recipient": job.get("contact_email"),
        }

    def pop_pending(self, job_id: str) -> dict[str, Any] | None:
        return self.pending.pop(job_id, None)

    def mark_handled(self, job_id: str, status: str, now: datetime | None = None) -> None:
        self.handled[job_id] = to_iso(now or utcnow())
        self._last_handled_status = getattr(self, "_last_handled_status", {})
        self._last_handled_status[job_id] = status

    def handled_status(self, job_id: str) -> str | None:
        return getattr(self, "_last_handled_status", {}).get(job_id)

    def daily(self, now: datetime | None = None) -> dict[str, Any]:
        date = (now or utcnow()).astimezone(timezone.utc).date().isoformat()
        daily = self.data.setdefault("metrics", {}).setdefault("daily", {})
        return daily.setdefault(date, {})

    def bump(self, key: str, amount: int = 1, now: datetime | None = None) -> int:
        day = self.daily(now)
        day[key] = int(day.get(key, 0)) + amount
        return int(day[key])

    def queue_job(self, job: dict[str, Any], limit: int = 50) -> None:
        queue = self.data.setdefault("llm_queue", [])
        if all(item.get("fingerprint") != job.get("fingerprint") for item in queue):
            queue.append(job)
        del queue[:-limit]

    def prune(self, now: datetime, seen_days: int = 45) -> None:
        prune_seen(self.seen, now, seen_days)
        prune_handled(self.handled, now, 7)

    def save(self, now: datetime | None = None) -> None:
        stamp = to_iso(now or utcnow())
        self.data["last_good_backup"] = stamp
        text = json.dumps(self.data, ensure_ascii=False, indent=2, sort_keys=True)
        if self.path.exists():
            try:
                atomic_write_text(backup_path(self.path), self.path.read_text(encoding="utf-8"))
            except OSError:
                pass
        atomic_write_text(self.path, text)
