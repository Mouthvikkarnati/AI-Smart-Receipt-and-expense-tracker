import pytest
from pydantic import ValidationError

from app.schemas import ReceiptExtraction, has_math_discrepancy, normalize_currency, parse_iso_date
from tests.helpers import receipt_payload


def test_receipt_extraction_normalizes_currency_to_upper_case() -> None:
    extraction = ReceiptExtraction(**receipt_payload(currency=" usd "))

    assert extraction.currency == "USD"


@pytest.mark.parametrize("bad_date", ["05/01/2024", "2024-5-1", "2024-02-30"])
def test_receipt_extraction_rejects_malformed_dates(bad_date: str) -> None:
    with pytest.raises(ValidationError):
        ReceiptExtraction(**receipt_payload(transaction_date=bad_date))


def test_parse_iso_date_accepts_strict_format() -> None:
    assert parse_iso_date("2024-05-01") == "2024-05-01"


def test_normalize_currency_rejects_non_iso_code() -> None:
    with pytest.raises(ValueError):
        normalize_currency("dollars")


@pytest.mark.parametrize("confidence", [-0.1, 1.5])
def test_receipt_extraction_rejects_confidence_outside_unit_interval(confidence: float) -> None:
    with pytest.raises(ValidationError):
        ReceiptExtraction(**receipt_payload(confidence_score=confidence))


def test_receipt_extraction_rejects_unknown_category() -> None:
    with pytest.raises(ValidationError):
        ReceiptExtraction(**receipt_payload(category="Entertainment"))


def test_line_item_quantity_defaults_to_one() -> None:
    payload = receipt_payload()
    payload["line_items"] = [{"item_name": "Tea", "unit_price": 2.0, "total_price": 2.0}]

    extraction = ReceiptExtraction(**payload)

    assert extraction.line_items[0].quantity == 1.0


def test_matching_totals_do_not_need_review() -> None:
    extraction = ReceiptExtraction(**receipt_payload())

    assert extraction.needs_review is False


def test_mismatched_totals_flag_needs_review() -> None:
    extraction = ReceiptExtraction(**receipt_payload(total_amount=20.0))

    assert extraction.needs_review is True


def test_zero_total_is_always_flagged() -> None:
    assert has_math_discrepancy([], 0.0, 0.0) is True


def test_receipt_without_line_items_is_not_flagged_by_math_check() -> None:
    assert has_math_discrepancy([], 1.0, 11.0) is False


def test_small_rounding_difference_is_within_tolerance() -> None:
    assert has_math_discrepancy([9.0, 1.0], 1.02, 11.0) is False
