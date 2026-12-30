from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .models import Fact, Profile
from .settings import ConfigError

FACT_TYPES = {"result", "skill", "project", "employer"}


def load_profile(path: str | Path = "profile.yaml") -> Profile:
    profile_path = Path(path)
    if not profile_path.exists():
        raise ConfigError(f"profile file missing: {path}")
    raw = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError("profile.yaml must be a mapping")
    identity = raw.get("identity")
    if not isinstance(identity, dict):
        raise ConfigError("profile.identity must be a mapping")
    name = str(identity.get("name", "")).strip()
    email = str(identity.get("email", "")).strip()
    if not name:
        raise ConfigError("profile.identity.name is required")
    if not email or "@" not in email:
        raise ConfigError("profile.identity.email is required")
    rules_raw = raw.get("rules") or []
    if not isinstance(rules_raw, list):
        raise ConfigError("profile.rules must be a list")
    facts_raw = raw.get("facts") or []
    if not isinstance(facts_raw, list):
        raise ConfigError("profile.facts must be a list")
    facts: list[Fact] = []
    ids: set[str] = set()
    for index, item in enumerate(facts_raw, start=1):
        if not isinstance(item, dict):
            raise ConfigError(f"profile.facts[{index}] must be a mapping")
        fact_id = str(item.get("id", "")).strip()
        fact_type = str(item.get("type", "")).strip().casefold()
        text = str(item.get("text", "")).strip()
        if not fact_id or fact_id in ids:
            raise ConfigError(f"profile.facts[{index}].id is missing or duplicated")
        if fact_type not in FACT_TYPES:
            raise ConfigError(f"profile.facts[{index}].type must be one of {sorted(FACT_TYPES)}")
        if not text:
            raise ConfigError(f"profile.facts[{index}].text is required")
        numbers_raw = item.get("numbers") or []
        if not isinstance(numbers_raw, list):
            raise ConfigError(f"profile.facts[{index}].numbers must be a list")
        facts.append(Fact(
            id=fact_id,
            type=fact_type,
            text=text,
            numbers=[str(value).strip() for value in numbers_raw if str(value).strip()],
        ))
        ids.add(fact_id)
    return Profile(
        identity=identity,
        rules=[str(rule).strip() for rule in rules_raw if str(rule).strip()],
        facts=facts,
    )
