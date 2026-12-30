from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .models import Job


@dataclass(slots=True)
class DedupeResult:
    unique: list[Job] = field(default_factory=list)
    duplicates: list[Job] = field(default_factory=list)


def dedupe_jobs(jobs: list[Job], seen: Mapping[str, str]) -> DedupeResult:
    """Drop already-seen fingerprints and duplicates within this batch."""
    result = DedupeResult()
    batch: set[str] = set()
    for job in jobs:
        key = job.fingerprint
        if not key or key in seen or key in batch:
            result.duplicates.append(job)
            continue
        batch.add(key)
        result.unique.append(job)
    return result
