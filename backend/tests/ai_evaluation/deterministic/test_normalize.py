"""Field normalization: equivalent values match; ambiguous or wrong ones don't."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from tests.ai_evaluation.framework import normalize as norm

pytestmark = [pytest.mark.deterministic]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 March 2026", date(2026, 3, 1)),
        ("March 1, 2026", date(2026, 3, 1)),
        ("2026-03-01", date(2026, 3, 1)),
    ],
)
def test_dates(text: str, expected: date) -> None:
    assert norm.dates(text) == [expected]


def test_ambiguous_slash_dates_are_never_parsed() -> None:
    assert norm.dates("starts on 03/04/2026") == []


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("ETB 45,000", Decimal(45000)),
        ("45.000,00 Birr", Decimal(45000)),
        ("ETB 207,000.00", Decimal(207000)),
        ("USD 12.5", Decimal("12.5")),
    ],
)
def test_money(text: str, amount: Decimal) -> None:
    assert norm.money(text)[0][0] == amount


def test_money_rule_needs_one_consistent_amount() -> None:
    assert norm.matches(
        "money", {"amount": 45000, "currency": "ETB"}, "a monthly salary of ETB 45,000"
    )
    assert not norm.matches(
        "money", {"amount": 45000, "currency": "ETB"}, "ETB 45,000 or ETB 48,000"
    )
    assert not norm.matches("money", {"amount": 45000, "currency": "USD"}, "ETB 45,000")


def test_identifiers_are_exact_tokens() -> None:
    assert norm.matches("exact", "EMP-2026-0147", "Employee ID: EMP-2026-0147")
    assert not norm.matches("exact", "EMP-2026-0147", "Employee ID: EMP-2026-01478")
    assert not norm.matches("exact", "INV-2026-014", "inv-2026-014")


def test_text_rules() -> None:
    assert norm.matches("text", "30 days", "giving 30 days written notice")
    assert norm.matches("text", ["90 days", "30 days"], "on 30 days notice")
    assert norm.matches("text", "A && B", "between A and B")
    assert not norm.matches("text", "A && B", "only A")


def test_date_rule_prefers_the_products_parsed_date() -> None:
    assert norm.matches("date", "2027-12-31", "starts 1 Jan 2026, ends 31 Dec 2027", "2027-12-31")
    assert not norm.matches(
        "date", "2027-12-31", "starts 1 January 2026 and ends 31 December 2027", "2026-01-01"
    )


def test_exact_match_is_strict_and_skips_structured_expectations() -> None:
    from tests.ai_evaluation.framework.normalize import exact_match

    assert exact_match("EMP-2026-0147", "EMP-2026-0147") is True
    assert exact_match("EMP-2026-0147", "EMP-2026-01477") is False
    assert exact_match("EMP-2026-0147", "Employee ID EMP-2026-0147") is False
    assert exact_match("2026-04-01", "1 April 2026", "2026-04-01") is True
    assert exact_match("2026-04-01", "1 April 2026", "2026-04-02") is False
    assert exact_match({"amount": 45000, "currency": "ETB"}, "ETB 45,000") is None
    assert exact_match(["a", "b"], "a") is None
