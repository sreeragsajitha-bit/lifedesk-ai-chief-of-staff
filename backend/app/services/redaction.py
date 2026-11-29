"""PII redaction utilities for activity logging."""

import re

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:"
    r"\+\d[\d\s\-]{6,}\d"
    r"|\(\d{2,5}\)\s?\d[\d\s\-]{4,}\d"
    r"|\d{3,4}[\-\s]\d{3,4}(?:[\-\s]\d{3,4})?"
    r"|\d{10,15}"
    r")(?!\w)"
)


def redact_pii(text: str) -> str:
    """Mask email addresses and phone-like sequences from audit log strings."""
    if not text:
        return ""
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    redacted = _PHONE_RE.sub("[REDACTED_PHONE]", redacted)
    return redacted
