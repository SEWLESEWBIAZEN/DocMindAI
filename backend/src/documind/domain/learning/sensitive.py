"""Keep secrets and unnecessary sensitive personal data out of memories.

Checked on everything that could be remembered (suggestions, edits, manual
entries). A hit means the text is never stored as a memory, whoever asks: the
reason is returned so the caller can say why, never the matched value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("api_key", re.compile(r"\b(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_\-]{16,}")),
    ("api_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("api_key", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("api_key", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b")),
    (
        "access_token",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    ),
    ("access_token", re.compile(r"\bbearer\s+[A-Za-z0-9._\-]{20,}", re.IGNORECASE)),
    (
        "password",
        re.compile(
            r"\b(?:password|passcode|passphrase|pwd|pin(?: code)?)\b\s*(?:is|was|=|:)\s*\S+",
            re.IGNORECASE,
        ),
    ),
    (
        "credential",
        re.compile(
            r"\b(?:api[ _-]?key|secret(?: key)?|access[ _-]?token|auth(?:entication)? token|"
            r"client[ _-]?secret|recovery code|2fa code|otp|one[- ]time code)\b"
            r"\s*(?:is|was|=|:)\s*\S+",
            re.IGNORECASE,
        ),
    ),
    (
        "security_answer",
        re.compile(
            r"\b(?:security question|security answer|mother'?s maiden name|"
            r"name of (?:my|your) first pet)\b",
            re.IGNORECASE,
        ),
    ),
    ("national_id", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b")),
)
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")

#: Special categories of personal data (GDPR art. 9) and similar: not needed to help
#: with documents, so never kept as a memory about someone.
_SENSITIVE_PERSONAL = re.compile(
    r"\b(?:diagnos(?:is|ed)|my (?:medical|health) (?:condition|history)|"
    r"(?:i|my \w+) (?:have|has|suffer from) (?:cancer|diabetes|hiv|aids|depression|anxiety|"
    r"adhd|autism|epilepsy|a disability)|pregnan(?:t|cy)|"
    r"my (?:religion|religious beliefs|sexual orientation|political (?:views|party))|"
    r"i am (?:gay|lesbian|bisexual|transgender|muslim|christian|jewish|hindu|buddhist|atheist)|"
    r"criminal record|my salary is|my home address|social security|passport number|"
    r"date of birth|my bank account)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SensitiveFinding:
    kind: str


def _luhn(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def find_sensitive(text: str) -> SensitiveFinding | None:
    for kind, pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            return SensitiveFinding(kind)
    for match in _CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return SensitiveFinding("payment_card")
    if _SENSITIVE_PERSONAL.search(text):
        return SensitiveFinding("sensitive_personal_data")
    return None
