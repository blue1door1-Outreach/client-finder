from __future__ import annotations

import re


def redact(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    result = str(text)
    for secret in secrets:
        if secret and len(secret) >= 6:
            result = result.replace(secret, "[REDACTED]")
    result = re.sub(r"\b\d{6,12}:[A-Za-z0-9_-]{25,}\b", "[REDACTED_BOT_TOKEN]", result)
    result = re.sub(r"\bgsk_[A-Za-z0-9]{20,}\b", "[REDACTED_GROQ_KEY]", result)
    result = re.sub(r"\bthk_[A-Za-z0-9_\-]{12,}\b", "[REDACTED_TOKENHARBOR_KEY]", result)
    result = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]{12,}=*", r"\1[REDACTED]", result)
    return result
