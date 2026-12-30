from __future__ import annotations

import re
from typing import Iterable

from .util import normalize_key, normalize_url

TECH_TERMS = tuple("""
Python Django Flask FastAPI JavaScript TypeScript React Vue Angular Node.js Express Java Spring Kotlin
Swift Rust C++ C# .NET PHP Laravel Ruby Rails SQL PostgreSQL MySQL SQLite MongoDB Redis Docker Kubernetes
AWS Azure GCP Terraform Ansible Jenkins GitHubActions GitLabCI Kafka RabbitMQ GraphQL gRPC HTML CSS Tailwind
Next.js Nuxt Svelte WordPress Shopify Pandas NumPy TensorFlow PyTorch Scikit-learn Airflow dbt Snowflake
BigQuery Supabase Firebase Linux Nginx Elasticsearch Celery Scrapy BeautifulSoup Selenium Playwright OpenAI
LangChain n8n Zapier
""".split())
TECH_TERMS = tuple(term.replace("GitHubActions", "GitHub Actions").replace("GitLabCI", "GitLab CI")
                   for term in TECH_TERMS)

EMPLOYER_LEXICON = (
    "Google", "Meta", "Facebook", "Amazon", "Microsoft", "Apple", "Netflix", "Uber",
    "Airbnb", "Stripe", "Shopify", "Salesforce", "Oracle", "IBM", "Intel", "Adobe", "Twitter",
)
_PAST_CLAIM = re.compile(
    r"\b(?:worked|working|employed|joined)\s+(?:at|for|with)\s+"
    r"([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3})", re.I)
_TIME_CLAIM = re.compile(r"\b(?:my\s+time|experience)\s+at\s+([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,2})", re.I)
_SUFFIX_EMPLOYER = re.compile(
    r"\b([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,2})\s+"
    r"(?:Inc|LLC|Ltd|Corp|Corporation|GmbH|PLC|Labs|Systems|Technologies)\b")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]{}\"']+", re.I)
_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(\s*(?:%|x|k|m|b|bn))?", re.I)


def term_in(text: str, term: str) -> bool:
    pattern = r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])"
    return re.search(pattern, text, re.I) is not None


def tech_violations(proposal: str, allowed_texts: Iterable[str]) -> list[str]:
    haystack = "\n".join(text for text in allowed_texts if text)
    violations: list[str] = []
    for term in TECH_TERMS:
        if term_in(proposal, term) and not term_in(haystack, term):
            violations.append(f"unsupported tech: {term}")
    return violations


def _in_ledger(candidate: str, ledger: str) -> bool:
    key = normalize_key(candidate)
    return bool(key) and re.search(rf"\b{re.escape(key)}\b", ledger) is not None


def employer_violations(proposal: str, ledger_texts: Iterable[str], job_text: str) -> list[str]:
    ledger = normalize_key("\n".join(ledger_texts))
    job = normalize_key(job_text)
    found: set[str] = set()
    violations: list[str] = []
    for pattern in (_PAST_CLAIM, _TIME_CLAIM):
        for match in pattern.finditer(proposal):
            candidate = match.group(1).strip()
            if candidate and candidate not in found:
                found.add(candidate)
                if not _in_ledger(candidate, ledger):
                    violations.append(f"unsupported employer: {candidate}")
    for name in EMPLOYER_LEXICON:
        if term_in(proposal, name) and name not in found:
            found.add(name)
            if not _in_ledger(name, ledger) and not _in_ledger(name, job):
                violations.append(f"unsupported employer: {name}")
    for match in _SUFFIX_EMPLOYER.finditer(proposal):
        candidate = match.group(0).strip()
        if candidate not in found:
            found.add(candidate)
            if not _in_ledger(candidate, ledger) and not _in_ledger(candidate, job):
                violations.append(f"unsupported employer: {candidate}")
    return violations


def urls_in(text: str) -> list[str]:
    return [match.group(0).rstrip(".,;:!?") for match in _URL.finditer(text or "")]


def url_violations(proposal: str, allowed_urls: Iterable[str]) -> list[str]:
    allowed = {normalize_url(url) for url in allowed_urls if url}
    return [f"unsupported URL: {url}" for url in urls_in(proposal) if normalize_url(url) not in allowed]


def number_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for match in _NUMBER.finditer(text or ""):
        number = match.group(1).replace(",", "")
        suffix = (match.group(2) or "").strip().casefold()
        tokens.add(number + suffix)
    return tokens


def number_violations(proposal: str, allowed: Iterable[str]) -> list[str]:
    allowed_tokens: set[str] = set()
    for item in allowed:
        allowed_tokens |= number_tokens(item)
    return [f"unsupported number: {token}" for token in sorted(number_tokens(proposal) - allowed_tokens)]
