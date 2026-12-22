from decimal import Decimal

import pytest

from app.normalize import (
    norm_invoice_number, norm_vendor, normalize_data, num_or_raw, parse_date, parse_number_token, to_decimal,
)


@pytest.mark.parametrize("text,expected", [
    ("1,234.50", "1234.50"),
    ("1.234,50", "1234.50"),
    ("1,23,456.00", "123456.00"),      # Indian grouping
    ("12,50", "12.50"),
    ("1,234", "1234"),                  # one thousand two hundred thirty-four, not 1.234
    ("1.234.567", "1234567"),
    ("0,500", "0.500"),
    ("(12.00)", "-12.00"),
    ("-45.99", "-45.99"),
    ("$1,000", "1000"),
    ("€ 1 234,50", "1234.50"),
    ("1'234.50", "1234.50"),
    ("100", "100"),
])
def test_parse_number_token(text, expected):
    assert parse_number_token(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["abc", "", "--", "n/a", "about 145", "12O.50", "1,2,x"])
def test_parse_number_token_rejects_non_numbers(text):
    assert parse_number_token(text) is None


def test_to_decimal_handles_float_without_binary_noise():
    assert to_decimal(0.1) + to_decimal(0.2) == Decimal("0.3")
    assert to_decimal(None) is None and to_decimal(True) is None


def test_num_or_raw_keeps_garbage_as_text_so_it_can_be_flagged():
    assert num_or_raw("1,234.50") == 1234.5
    assert num_or_raw("  ") is None
    assert num_or_raw("twelve") == "twelve"


def test_vendor_normalisation_ignores_case_punctuation_and_legal_suffix():
    assert norm_vendor("ACME Office Supplies Ltd.") == norm_vendor("Acme Office Supplies Limited") == "acme office supplies"
    assert norm_vendor(None) == ""


@pytest.mark.parametrize("a,b", [("INV-1042", "inv 1042"), ("INV-01042", "INV1042"), ("00123", "123"), ("2026-0457", "20260457")])
def test_same_invoice_numbers_match(a, b):
    assert norm_invoice_number(a) == norm_invoice_number(b)


def test_different_invoice_numbers_do_not_match():
    assert norm_invoice_number("INV-1042") != norm_invoice_number("INV-1052")
    assert norm_invoice_number("A-10") != norm_invoice_number("B-10")


def test_parse_date():
    assert parse_date("2026-12-01")[0].day == 1
    assert parse_date(None) == (None, False)
    assert parse_date("01/12/2026") == (None, True)
    assert parse_date("2026-13-40") == (None, True)


def test_normalize_data_shapes_everything():
    d = normalize_data({
        "document_type": "Credit Note", "vendor_name": "  Acme ", "currency": "usd", "total": "1,200.50",
        "line_items": [{"description": "x", "quantity": "2", "unit_price": 3, "amount": "6"}, "junk", {}],
        "uncertain_fields": [{"field": "total", "reason": "blurry"}, {"nofield": 1}],
        "marked_as": ["PAID", ""], "contains_multiple_invoices": 1,
    })
    assert d["document_type"] == "credit_note" and d["vendor_name"] == "Acme" and d["currency"] == "USD"
    assert d["total"] == 1200.5
    assert d["line_items"] == [{"description": "x", "quantity": 2.0, "unit_price": 3.0, "amount": 6.0}]
    assert d["uncertain_fields"] == [{"field": "total", "reason": "blurry"}]
    assert d["marked_as"] == ["PAID"] and d["contains_multiple_invoices"] is True
    assert d["invoice_number"] is None


def test_normalize_data_survives_empty_input():
    assert normalize_data(None)["line_items"] == []
