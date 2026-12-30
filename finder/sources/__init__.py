from __future__ import annotations

from typing import Callable

from ..models import FetchResult
from ..settings import SourceConfig
from . import reddit, remoteok, remotive, wwr

Fetcher = Callable[[SourceConfig, object, object, str, int], FetchResult]

FETCHERS: dict[str, Fetcher] = {
    "wwr": wwr.fetch,
    "remoteok": remoteok.fetch,
    "remotive": remotive.fetch,
    "reddit": reddit.fetch,
}

__all__ = ["FETCHERS", "reddit", "remoteok", "remotive", "wwr"]
