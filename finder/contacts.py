from __future__ import annotations

import re

_EMAIL_RE = re.compile(
    r"(?<![\w.+-])([A-Za-z0-9._%+-]{1,64})@([A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24})(?![\w.-])"
)


def is_safe_email(email: str) -> bool:
    if not email or len(email) > 254 or any(ch in email for ch in "\r\n\t <>\"'"):
        return False
    if email.count("@") != 1 or ".." in email:
        return False
    local, domain = email.rsplit("@", 1)
    return bool(local and domain and "." in domain and not domain.startswith(".") and not domain.endswith("."))


def extract_emails(text: str) -> list[str]:
    found: list[str] = []
    for match in _EMAIL_RE.finditer(text or ""):
        email = match.group(1).lower() + "@" + match.group(2).lower()
        if is_safe_email(email) and email not in found:
            found.append(email)
    return found
