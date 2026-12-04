"""Type-aware value normalisation for comparing extracted values with expectations.

Rules (documented in docs/ai-evaluation/README.md):

* ``exact`` (identifiers, account numbers, legal references): the expected value
  must appear verbatim, case-sensitive, as a whole token. No fuzzy matching.
* ``normalized``: equal after Unicode NFKC, case folding, markdown and
  whitespace removal.
* ``text``: the normalised expected phrase appears in the normalised value
  (the product keeps values "in the document's own words").
* ``date``: the same calendar date. Only unambiguous spellings are parsed;
  ``03/04/2026`` is ambiguous and never parses.
* ``money``: the same amount and, when both sides state one, the same currency.
  Every currency-tagged amount in the value must agree.
* ``number``: the value states exactly one number and it is the expected one.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

_MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
_MONTH_RE = "|".join(_MONTHS)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_RE})\s*,?\s+(\d{{4}})\b", re.I)
_MDY = re.compile(rf"\b({_MONTH_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})\b", re.I)
_SLASH = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")

CURRENCIES = {
    "etb": "ETB",
    "birr": "ETB",
    "br": "ETB",
    "usd": "USD",
    "$": "USD",
    "us$": "USD",
    "eur": "EUR",
    "€": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "gbp": "GBP",
    "£": "GBP",
    "kes": "KES",
}
_CUR = r"(?:ETB|Birr|Br|USD|US\$|\$|EUR|€|euros?|GBP|£|KES)"
_NUM = r"\d{1,3}(?:[,.\s]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_MONEY_BEFORE = re.compile(rf"({_CUR})\s?({_NUM})", re.I)
_MONEY_AFTER = re.compile(rf"({_NUM})\s?({_CUR})(?![a-z])", re.I)
_NUMBER = re.compile(rf"(?<![\w.])({_NUM})(?![\w])")


def text(value: Any) -> str:
    raw = unicodedata.normalize("NFKC", str(value))
    raw = raw.replace("**", "").replace("__", "").replace("`", "")
    raw = re.sub(r"\s+", " ", raw).strip().casefold()
    return raw.strip(" .;:,")


def contains_phrase(haystack: str, needle: str) -> bool:
    h, n = text(haystack), text(needle)
    if not n:
        return False
    return re.search(rf"(?<!\w){re.escape(n)}(?!\w)", h) is not None


def dates(value: str) -> list[date]:
    """Every unambiguous calendar date written in ``value``."""
    found: list[date] = []
    for y, m, d in _ISO.findall(value):
        found += _make(int(y), int(m), int(d))
    for d, mon, y in _DMY.findall(value):
        found += _make(int(y), _MONTHS[mon.lower()], int(d))
    for mon, d, y in _MDY.findall(value):
        found += _make(int(y), _MONTHS[mon.lower()], int(d))
    for a, b, y in _SLASH.findall(value):
        first, second = int(a), int(b)
        if first > 12 >= second:  # only day/month order is possible
            found += _make(int(y), second, first)
        elif second > 12 >= first:  # only month/day order is possible
            found += _make(int(y), first, second)
        # both <= 12: ambiguous, never guessed
    return found


def _make(y: int, m: int, d: int) -> list[date]:
    try:
        return [date(y, m, d)]
    except ValueError:
        return []


def parse_decimal(raw: str) -> Decimal | None:
    s = raw.strip().replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", s):  # 45.000,00
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?", s):  # 45,000.00
        s = s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):  # 45.000 (thousands)
        s = s.replace(".", "")
    elif re.fullmatch(r"\d+,\d{1,2}", s):  # 12,5
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def money(value: str) -> list[tuple[Decimal, str]]:
    out: list[tuple[Decimal, str]] = []
    for cur, num in _MONEY_BEFORE.findall(value):
        amount = parse_decimal(num)
        if amount is not None:
            out.append((amount, CURRENCIES[cur.lower()]))
    for num, cur in _MONEY_AFTER.findall(value):
        amount = parse_decimal(num)
        if amount is not None:
            out.append((amount, CURRENCIES[cur.lower()]))
    return list(dict.fromkeys(out))


def numbers(value: str) -> list[Decimal]:
    out = []
    for raw in _NUMBER.findall(value):
        n = parse_decimal(raw)
        if n is not None:
            out.append(n)
    return list(dict.fromkeys(out))


def expected_money(expected: Any) -> tuple[Decimal, str | None]:
    if isinstance(expected, dict):
        return Decimal(str(expected["amount"])), expected.get("currency")
    parsed = money(str(expected))
    if parsed:
        return parsed[0]
    n = parse_decimal(str(expected))
    if n is None:
        raise ValueError(f"not an amount: {expected!r}")
    return n, None


def exact_match(expected: Any, value: str, value_date: str | None = None) -> bool | None:
    """Strict: the stored value is exactly the expected one (whitespace collapsed); for a
    date, the product's own ISO date must equal it. ``None`` when the expectation is
    structured (money, alternatives) and has no single exact form."""
    if isinstance(expected, (dict, list)) or (isinstance(expected, str) and " && " in expected):
        return None
    if value_date is not None and _ISO_DATE.fullmatch(str(expected)):
        return bool(value_date == expected)
    return " ".join(str(value).split()) == " ".join(str(expected).split())


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def matches(rule: str, expected: Any, value: str, value_date: str | None = None) -> bool:
    """Does an extracted ``value`` (and its ISO ``value_date``) equal ``expected``?"""
    if isinstance(expected, list):  # alternatives
        return any(matches(rule, e, value, value_date) for e in expected)
    if isinstance(expected, str) and " && " in expected:  # every part must be stated
        return all(contains_phrase(value, part) for part in expected.split(" && "))
    if rule == "exact":
        token = str(expected)
        return re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", value) is not None
    if rule == "normalized":
        return text(value) == text(expected)
    if rule == "text":
        return contains_phrase(value, str(expected))
    if rule == "date":
        want = date.fromisoformat(str(expected))
        if value_date:
            try:
                return date.fromisoformat(value_date[:10]) == want
            except ValueError:
                return False
        found = set(dates(value))
        return found == {want}
    if rule == "money":
        amount, currency = expected_money(expected)
        tagged = money(value)
        if tagged:
            return all(a == amount and (currency is None or c == currency) for a, c in tagged)
        return numbers(value) == [amount]
    if rule == "number":
        return numbers(value) == [Decimal(str(expected))]
    raise ValueError(f"unknown match rule {rule!r}")


def same_value(rule: str, a: str, b: str, a_date: str | None, b_date: str | None) -> bool:
    """Comparison: do two extracted values say the same thing under ``rule``?"""
    if rule == "date":
        if a_date and b_date:
            return a_date[:10] == b_date[:10]
        return set(dates(a)) == set(dates(b)) and bool(dates(a))
    if rule == "money":
        ma, mb = money(a), money(b)
        if ma or mb:
            return set(ma) == set(mb)
        return numbers(a) == numbers(b)
    if rule == "number":
        return numbers(a) == numbers(b)
    if rule == "exact":
        return " ".join(a.split()) == " ".join(b.split())
    return text(a) == text(b)
