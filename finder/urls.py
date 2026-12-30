from __future__ import annotations

import hashlib
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .text import normalize_key

_TRACKING = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "ref_src", "source", "gh_src", "fbclid", "gclid",
}


def normalize_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.casefold()
    host = (parts.hostname or "").casefold()
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    if port and not ((parts.scheme == "https" and port == 443) or (parts.scheme == "http" and port == 80)):
        host = f"{host}:{port}"
    path = parts.path.rstrip("/") or "/"
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.casefold() not in _TRACKING]
    return urlunsplit((parts.scheme.casefold() or "https", host, path, urlencode(sorted(query)), ""))


def fingerprint(title: str, company: str | None, url: str) -> str:
    """Cross-board identity: normalized title+company; URL is the fallback."""
    title_key = normalize_key(title)
    key = f"{title_key}|{normalize_key(company)}" if title_key else normalize_url(url)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
