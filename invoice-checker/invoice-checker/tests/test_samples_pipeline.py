"""Run every sample invoice through normalise -> real PDF text layer -> validate, using the ground-truth
extraction as a *perfect* reader. This tests our checks against real PDFs. It does NOT test the AI."""
import copy

import pytest

from app.normalize import normalize_data
from app.textcheck import amount_in_text, extract_pdf_text, has_text_layer, invoice_number_in_text, numbers_in_text
from app.validate import validate


def doc_text(out, name):
    return extract_pdf_text((out / name).read_bytes()) if name.endswith(".pdf") else None


def test_every_sample_gets_the_expected_verdict(samples):
    out, gt = samples
    known = []
    for name, spec in gt.items():
        data = normalize_data(spec["extraction"])
        res = validate(data, doc_text=doc_text(out, name), known=known, self_id=name)
        failed = {i["code"] for i in res["issues"] if i["severity"] in ("error", "warning")}
        assert res["status"] == spec["expected_status"], f"{name}: {res['issues']}"
        assert set(spec["expected_codes"]) <= failed, f"{name}: wanted {spec['expected_codes']}, got {failed}"
        if spec["expected_status"] == "ok":
            assert failed == set(), name
        known.append({"id": name, "filename": name, "uploaded_at": "", "decision": "pending", "file_hash": name, "data": data})


def test_digital_pdfs_have_a_text_layer_and_the_scan_does_not(samples):
    out, gt = samples
    assert all(has_text_layer(doc_text(out, n)) for n in gt if n.endswith(".pdf"))
    assert doc_text(out, "05_scan_skewed_harbour.png") is None


def test_european_number_format_is_found_in_text(samples):
    out, _ = samples
    text = extract_pdf_text((out / "04_german_euro_format.pdf").read_bytes())
    assert amount_in_text(3195.15, text) is True       # printed as 3.195,15
    assert amount_in_text(3195.16, text) is False
    assert invoice_number_in_text("2026-0457", text) is True


def test_dates_do_not_pollute_the_number_set(samples):
    out, _ = samples
    nums = numbers_in_text(extract_pdf_text((out / "04_german_euro_format.pdf").read_bytes()))
    # the invoice date (dd.mm.yyyy) and due date must not leak '15', '11', '12' as if they were amounts
    assert 15 not in nums and 11 not in nums


# What if the AI misreads? These simulate typical misreads on top of a clean digital PDF.
@pytest.mark.parametrize("field,wrong,expected_code", [
    ("total", 154.24, "text_total"),                 # digits swapped
    ("invoice_number", "INV-1024", "text_number"),
    ("vendor_name", "Zenith Plumbing Co", "text_vendor"),
])
def test_ai_misreads_on_a_digital_pdf_are_caught(samples, field, wrong, expected_code):
    out, gt = samples
    name = "01_clean_acme_inv1042.pdf"
    ex = copy.deepcopy(gt[name]["extraction"])
    ex[field] = wrong
    res = validate(normalize_data(ex), doc_text=doc_text(out, name))
    assert res["status"] == "review"
    assert expected_code in {i["code"] for i in res["issues"]}


def test_ai_misread_on_a_scan_is_caught_by_the_arithmetic(samples):
    out, gt = samples
    ex = copy.deepcopy(gt["05_scan_skewed_harbour.png"]["extraction"])
    ex["total"] = 880.48        # '6' read as '8'
    res = validate(normalize_data(ex), doc_text=None)
    assert res["status"] == "review" and "total_math" in {i["code"] for i in res["issues"]}


def test_ai_misread_of_a_scanned_line_amount_is_caught(samples):
    out, gt = samples
    ex = copy.deepcopy(gt["05_scan_skewed_harbour.png"]["extraction"])
    ex["line_items"][0]["amount"] = 120.0       # 720.00 read as 120.00
    res = validate(normalize_data(ex), doc_text=None)
    codes = {i["code"] for i in res["issues"]}
    assert res["status"] == "review" and {"line_math", "lines_sum"} <= codes
