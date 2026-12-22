from datetime import date

import pytest

from app.normalize import normalize_data
from app.validate import validate

TODAY = date(2026, 12, 22)
DOC_TEXT = ("Acme Office Supplies Ltd. INVOICE No. INV-1042 Date 02 Dec 2026 Bill to Riverton City Council "
            "Subtotal 134.48 Sales tax 10.76 TOTAL DUE 145.24")


def good(**over):
    d = {
        "document_type": "invoice", "vendor_name": "Acme Office Supplies Ltd.", "invoice_number": "INV-1042",
        "invoice_date": "2026-12-02", "due_date": "2027-01-01", "currency": "USD",
        "line_items": [
            {"description": "Paper", "quantity": 5, "unit_price": 4.5, "amount": 22.5},
            {"description": "Toner", "quantity": 2, "unit_price": 49.99, "amount": 99.98},
            {"description": "Stapler", "quantity": 1, "unit_price": 12.0, "amount": 12.0},
        ],
        "subtotal": 134.48, "tax_rate": 8, "tax_amount": 10.76, "total": 145.24,
    }
    d.update(over)
    return normalize_data(d)


def run(data, **kw):
    kw.setdefault("today", TODAY)
    return validate(data, **kw)


def failing(res, severity=None):
    return {i["code"] for i in res["issues"] if severity is None or i["severity"] == severity}


def outcome(res, code):
    return next(c["outcome"] for c in res["checks"] if c["code"] == code)


def test_clean_invoice_is_ok():
    res = run(good(), doc_text=DOC_TEXT)
    assert res["status"] == "ok" and res["issues"] == []


def test_clean_scan_is_ok_because_the_arithmetic_reconciles():
    res = run(good(), doc_text=None)
    assert res["status"] == "ok"
    assert outcome(res, "text_total") == "skip"


# ---------------------------------------------------------------- arithmetic
def test_total_that_does_not_match_the_maths_is_an_error():
    res = run(good(total=155.24), doc_text=None)
    assert res["status"] == "review" and "total_math" in failing(res, "error")
    msg = next(i["message"] for i in res["issues"] if i["code"] == "total_math")
    assert "145.24" in msg and "155.24" in msg


def test_one_cent_rounding_is_tolerated():
    assert run(good(total=145.25), doc_text=None)["status"] == "ok"


def test_lines_not_adding_to_subtotal_is_an_error():
    d = good()
    d["line_items"][1]["amount"] = 109.98
    d["line_items"][1]["unit_price"] = 54.99
    res = run(d, doc_text=None)
    assert "lines_sum" in failing(res, "error")


def test_quantity_times_price_mismatch_is_a_warning():
    d = good()
    d["line_items"][0]["amount"] = 25.0
    d["subtotal"], d["total"] = 137.0 - 0.0 + 0.0 - 0.52 + 0.52, 148.0   # keep sums consistent; only the line maths is off
    d["subtotal"] = 136.98
    d["tax_amount"] = 10.96
    d["total"] = 147.94
    res = run(d, doc_text=None)
    assert "line_math" in failing(res, "warning") and "lines_sum" not in failing(res)


def test_discount_and_shipping_are_part_of_the_total():
    d = good(discount=10, shipping=5, tax_rate=None, tax_amount=None, total=129.48)
    assert run(d, doc_text=None)["status"] == "ok"
    assert "total_math" in failing(run(good(discount=10, shipping=5, tax_rate=None, tax_amount=None, total=134.48), doc_text=None))


def test_missing_tax_amount_is_hinted_when_total_is_higher():
    res = run(good(tax_amount=None, tax_rate=None), doc_text=None)
    msg = next(i["message"] for i in res["issues"] if i["code"] == "total_math")
    assert "tax" in msg.lower() and "missing" in msg.lower()


def test_tax_rate_inconsistent_with_tax_amount_is_a_warning():
    res = run(good(tax_rate=18), doc_text=None)
    assert "tax_rate" in failing(res, "warning")


def test_total_derived_from_lines_when_subtotal_is_missing():
    d = good(subtotal=None)
    assert run(d, doc_text=None)["status"] == "ok"
    assert "total_math" in failing(run(good(subtotal=None, total=200), doc_text=None), "error")


# ---------------------------------------------------------------- the document
@pytest.mark.parametrize("dtype", ["credit_note", "statement", "receipt", "quote", "purchase_order", "other"])
def test_non_invoices_are_errors(dtype):
    assert "doc_type" in failing(run(good(document_type=dtype), doc_text=DOC_TEXT), "error")


def test_negative_total_is_an_error():
    d = good(total=-145.24, subtotal=-134.48, tax_amount=-10.76)
    assert "positive_total" in failing(run(d, doc_text=None), "error")


def test_multiple_invoices_in_one_file_is_an_error():
    assert "single_invoice" in failing(run(good(contains_multiple_invoices=True), doc_text=None), "error")


@pytest.mark.parametrize("stamp", ["REMINDER", "COPY", "Duplicate invoice", "PAID", "Pro forma"])
def test_stamps_are_warnings(stamp):
    assert "stamps" in failing(run(good(marked_as=[stamp]), doc_text=None), "warning")


def test_harmless_stamp_is_ignored():
    assert run(good(marked_as=["ORIGINAL"]), doc_text=None)["status"] == "ok"


def test_the_ai_unsure_flags_become_one_warning_each():
    d = good(uncertain_fields=[{"field": "invoice_date", "reason": "01/02 could be either"}, {"field": "total", "reason": "blurry"}])
    res = run(d, doc_text=None)
    assert [i["field"] for i in res["issues"] if i["code"] == "ai_unsure"] == ["invoice_date", "total"]
    assert res["status"] == "review"


# ------------------------------------------------------------ missing / invalid
@pytest.mark.parametrize("field", ["vendor_name", "invoice_number", "invoice_date", "total"])
def test_missing_required_field_is_an_error(field):
    res = run(good(**{field: None}), doc_text=None)
    assert "required" in failing(res, "error")


def test_missing_due_date_is_only_informational():
    res = run(good(due_date=None), doc_text=None)
    assert res["status"] == "ok" and "due_date" in failing(res, "info")


def test_missing_or_odd_currency_is_a_warning():
    assert "currency" in failing(run(good(currency=None), doc_text=None), "warning")
    assert "currency" in failing(run(good(currency="$"), doc_text=None), "warning")


def test_text_in_a_money_field_is_an_error():
    res = run(good(total="about 145"), doc_text=None)
    assert "numeric" in failing(res, "error")


# ---------------------------------------------------------------------- dates
def test_due_before_invoice_date_is_an_error():
    assert "dates" in failing(run(good(due_date="2026-11-01"), doc_text=None), "error")


def test_unparseable_date_is_an_error():
    assert "dates" in failing(run(good(invoice_date="02/12/2026"), doc_text=None), "error")


def test_future_and_stale_dates_are_warnings():
    assert "dates" in failing(run(good(invoice_date="2027-03-01", due_date=None), doc_text=None), "warning")
    assert "dates" in failing(run(good(invoice_date="2025-01-01", due_date=None), doc_text=None), "warning")


# ----------------------------------------------------------------- duplicates
def prior(num="INV-1042", vendor="Acme Office Supplies Ltd.", total=145.24, date_="2026-12-02", decision="approved", file_hash="aaa", id_="old1"):
    return {"id": id_, "filename": "old.pdf", "uploaded_at": "x", "decision": decision, "file_hash": file_hash,
            "data": good(invoice_number=num, vendor_name=vendor, total=total, invoice_date=date_)}


@pytest.mark.parametrize("num,vendor", [
    ("INV-1042", "Acme Office Supplies Ltd."),
    ("inv 1042", "ACME OFFICE SUPPLIES LIMITED"),
    ("INV-01042", "Acme Office Supply Ltd"),         # one-letter vendor typo
])
def test_same_invoice_in_different_clothes_is_an_error(num, vendor):
    res = run(good(), doc_text=None, known=[prior(num, vendor)])
    assert "dup_invoice" in failing(res, "error")
    assert next(i for i in res["issues"] if i["code"] == "dup_invoice")["ref"] == "old1"


def test_same_number_and_total_with_a_misread_vendor_is_still_a_duplicate():
    assert "dup_invoice" in failing(run(good(), doc_text=None, known=[prior(vendor="Totally Different Name")]), "error")


def test_same_vendor_same_total_close_date_new_number_is_only_a_warning():
    res = run(good(invoice_number="INV-1057", invoice_date="2026-12-04"), doc_text=None, known=[prior()])
    assert "dup_invoice" in failing(res, "warning") and "dup_invoice" not in failing(res, "error")


def test_monthly_recurring_invoice_is_not_flagged():
    res = run(good(invoice_number="INV-1099", invoice_date="2026-12-20", due_date=None), doc_text=None, known=[prior()])
    assert "dup_invoice" not in failing(res)


def test_different_vendor_same_amount_is_not_a_duplicate():
    res = run(good(invoice_number="X-9", vendor_name="Brightline Cleaning"), doc_text=None, known=[prior()])
    assert "dup_invoice" not in failing(res)


def test_same_file_twice_is_an_error():
    res = run(good(invoice_number="INV-7"), doc_text=None, known=[prior(num="Z-1", total=1, file_hash="same")], file_hash="same")
    assert "dup_file" in failing(res, "error")


def test_an_invoice_is_never_a_duplicate_of_itself():
    res = run(good(), doc_text=None, known=[prior(id_="me")], self_id="me")
    assert res["status"] == "ok"


# ------------------------------------------------------------- text cross-check
def test_total_missing_from_document_text_is_an_error():
    res = run(good(), doc_text=DOC_TEXT.replace("145.24", "999.99"))
    assert "text_total" in failing(res, "error")


def test_invoice_number_and_vendor_missing_from_text_are_warnings():
    text = "Some completely different looking page that is long enough to count as text. Total 145.24"
    res = run(good(), doc_text=text)
    assert {"text_number", "text_vendor"} <= failing(res, "warning")


def test_scan_with_no_way_to_verify_the_total_is_a_warning():
    d = good(subtotal=None, line_items=[], tax_amount=None, tax_rate=None)
    res = run(d, doc_text=None)
    assert "verifiable" in failing(res, "warning") and res["status"] == "review"


def test_checks_list_is_complete_and_shows_passes():
    res = run(good(), doc_text=DOC_TEXT)
    assert sum(c["outcome"] == "pass" for c in res["checks"]) >= 10
