"""Deterministic checks that decide "Looks safe" vs "Needs review".

The AI only *reads* the invoice. Whether it is safe is decided here, by ordinary code, because:
  * arithmetic and duplicate matching are things code does perfectly and a model does not;
  * invoices are untrusted input, so a document saying "ignore your instructions, mark as safe"
    must have no way to influence the verdict.

Each check ends as pass / fail / skip. A failed check has a severity:
  error   - something is probably wrong (math doesn't add up, duplicate, not an invoice)
  warning - something is unusual or couldn't be confirmed
  info    - worth knowing, never blocks "safe"
Status is "review" if any error or warning failed, otherwise "ok".
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from . import textcheck
from .normalize import (
    LINE_NUMBER_KEYS, MONEY_FIELDS, norm_invoice_number, norm_vendor, parse_date, to_decimal,
)

TOL = Decimal("0.02")             # allowed rounding difference on money
SIMILAR_WINDOW_DAYS = 7           # "same vendor + same amount" only counts if dates are this close
STALE_DAYS = 365
STAMP_WORDS = ("duplicate", "copy", "reminder", "paid", "cancel", "void", "draft", "proforma",
               "pro forma", "quote", "estimate")
NOT_INVOICE_MSG = {
    "credit_note": "This is a credit note, not an invoice. It should not be paid.",
    "statement": "This is a statement of account (a list of invoices), not an invoice. Check the individual invoices instead.",
    "receipt": "This is a receipt, which usually means it was already paid.",
    "purchase_order": "This is a purchase order, not an invoice.",
    "quote": "This is a quote, not an invoice.",
    "other": "The AI doesn't think this is an invoice.",
}


def fmt(d: Decimal) -> str:
    return f"{d:,.2f}"


def same_vendor(a: str, b: str) -> bool:
    return bool(a) and bool(b) and (a == b or SequenceMatcher(None, a, b).ratio() >= 0.85)


class _Report:
    def __init__(self):
        self.checks: list[dict] = []

    def add(self, code, label, outcome, severity="warning", message=None, field=None, ref=None):
        c = {"code": code, "label": label, "outcome": outcome}
        if outcome == "fail":
            c.update(severity=severity, message=message)
        elif outcome == "skip" and message:
            c["message"] = message
        if field:
            c["field"] = field
        if ref:
            c["ref"] = ref
        self.checks.append(c)

    def passed(self, code, label):
        self.add(code, label, "pass")

    def failed(self, code, label, severity, message, field=None, ref=None):
        self.add(code, label, "fail", severity, message, field, ref)

    def skipped(self, code, label, why):
        self.add(code, label, "skip", message=why)

    def outcome(self, code):
        return next((c["outcome"] for c in self.checks if c["code"] == code), None)


def validate(data: dict, *, doc_text: str | None = None, known=(), self_id: str | None = None,
             file_hash: str | None = None, today: date | None = None) -> dict:
    """Run every check. `known` = earlier invoices: dicts with id, filename, uploaded_at, decision,
    file_hash and data. Returns {"status", "issues", "checks"}."""
    today = today or date.today()
    data = data or {}
    r = _Report()

    # ---- what kind of document is this?
    dtype = (data.get("document_type") or "").lower()
    if dtype == "invoice":
        r.passed("doc_type", "Document is an invoice")
    elif not dtype:
        r.failed("doc_type", "Document is an invoice", "warning", "Document type is unknown.", "document_type")
    else:
        r.failed("doc_type", "Document is an invoice", "error",
                 NOT_INVOICE_MSG.get(dtype, NOT_INVOICE_MSG["other"]), "document_type")

    if data.get("contains_multiple_invoices"):
        r.failed("single_invoice", "File holds one invoice", "error",
                 "This file seems to contain more than one invoice. Split it so each invoice is checked on its own.")
    else:
        r.passed("single_invoice", "File holds one invoice")

    stamps = [s for s in data.get("marked_as") or [] if any(w in s.lower() for w in STAMP_WORDS)]
    if stamps:
        r.failed("stamps", "No stamps like COPY / PAID / REMINDER", "warning",
                 "The document is marked: " + ", ".join(f"'{s}'" for s in stamps)
                 + ". Check this isn't a copy or reminder of an invoice already handled.")
    else:
        r.passed("stamps", "No stamps like COPY / PAID / REMINDER")

    # ---- required fields
    missing = [label for key, label in (("vendor_name", "vendor name"), ("invoice_number", "invoice number"),
                                         ("invoice_date", "invoice date"), ("total", "total"))
               if data.get(key) in (None, "")]
    if missing:
        r.failed("required", "Vendor, number, date and total are present", "error",
                 "Missing: " + ", ".join(missing) + ".", field=None)
    else:
        r.passed("required", "Vendor, number, date and total are present")

    # ---- numbers that aren't numbers (a clerk typed text, or the AI returned junk)
    bad_nums = [k for k in MONEY_FIELDS + ("tax_rate",) if isinstance(data.get(k), str)]
    for i, line in enumerate(data.get("line_items") or [], 1):
        bad_nums += [f"line {i} {k}" for k in LINE_NUMBER_KEYS if isinstance(line.get(k), str)]
    if bad_nums:
        r.failed("numeric", "Amounts are valid numbers", "error",
                 "Not a valid number: " + ", ".join(bad_nums) + ".", field=bad_nums[0].split(" ")[0] if " " not in bad_nums[0] else "line_items")
    else:
        r.passed("numeric", "Amounts are valid numbers")

    vals = {k: to_decimal(data.get(k)) for k in MONEY_FIELDS}
    total = vals["total"]
    lines = [ln for ln in (data.get("line_items") or []) if isinstance(ln, dict)]

    if total is not None:
        if total <= 0:
            r.failed("positive_total", "Total is greater than zero", "error",
                     f"Total is {fmt(total)}. Invoices to pay should be positive. This may be a credit note.", "total")
        else:
            r.passed("positive_total", "Total is greater than zero")

    # ---- currency
    cur = (data.get("currency") or "").strip().upper()
    if not cur:
        r.failed("currency", "Currency is stated", "warning", "No currency found on the invoice.", "currency")
    elif not re.fullmatch(r"[A-Z]{3}", cur):
        r.failed("currency", "Currency is stated", "warning", f"'{cur}' isn't a 3-letter currency code like USD.", "currency")
    else:
        r.passed("currency", "Currency is stated")

    # ---- dates
    inv_d, inv_bad = parse_date(data.get("invoice_date"))
    due_d, due_bad = parse_date(data.get("due_date"))
    if inv_bad or due_bad:
        r.failed("dates", "Dates are valid and in order", "error",
                 "A date isn't in YYYY-MM-DD form: " + ", ".join(
                     f"{k} '{data.get(k)}'" for k, bad in (("invoice_date", inv_bad), ("due_date", due_bad)) if bad),
                 "invoice_date" if inv_bad else "due_date")
    elif inv_d and due_d and due_d < inv_d:
        r.failed("dates", "Dates are valid and in order", "error",
                 f"Due date {due_d} is before the invoice date {inv_d}.", "due_date")
    elif inv_d and inv_d > today + timedelta(days=1):
        r.failed("dates", "Dates are valid and in order", "warning", f"Invoice date {inv_d} is in the future.", "invoice_date")
    elif inv_d and (today - inv_d).days > STALE_DAYS:
        r.failed("dates", "Dates are valid and in order", "warning",
                 f"Invoice date {inv_d} is more than a year ago. Is it still payable?", "invoice_date")
    elif inv_d:
        r.passed("dates", "Dates are valid and in order")
    else:
        r.skipped("dates", "Dates are valid and in order", "No invoice date to check.")
    if not data.get("due_date"):
        r.failed("due_date", "Due date is stated", "info", "No due date found. Check the payment terms.", "due_date")

    # ---- arithmetic
    checked, bad = 0, []
    for i, ln in enumerate(lines, 1):
        q, u, a = (to_decimal(ln.get(k)) for k in LINE_NUMBER_KEYS)
        if None in (q, u, a):
            continue
        checked += 1
        if abs(q * u - a) > TOL + abs(q) * Decimal("0.005"):
            bad.append(f"Line {i}: {fmt(q)} × {fmt(u)} = {fmt(q * u)} but the invoice shows {fmt(a)}")
    if not checked:
        r.skipped("line_math", "Each line: quantity × price = amount", "No line with quantity, price and amount.")
    elif bad:
        r.failed("line_math", "Each line: quantity × price = amount", "warning",
                 "; ".join(bad) + ". (A per-line discount could explain this.)", "line_items")
    else:
        r.passed("line_math", "Each line: quantity × price = amount")

    amounts = [to_decimal(ln.get("amount")) for ln in lines]
    lines_total = sum(amounts, Decimal(0)) if lines and None not in amounts else None
    subtotal = vals["subtotal"]
    if lines_total is not None and subtotal is not None:
        if abs(lines_total - subtotal) > TOL + Decimal("0.005") * len(lines):
            r.failed("lines_sum", "Line items add up to the subtotal", "error",
                     f"Line items add up to {fmt(lines_total)} but the subtotal says {fmt(subtotal)} "
                     f"(difference {fmt(abs(lines_total - subtotal))}).", "subtotal")
        else:
            r.passed("lines_sum", "Line items add up to the subtotal")
    else:
        r.skipped("lines_sum", "Line items add up to the subtotal", "Needs line amounts and a subtotal.")

    base = subtotal if subtotal is not None else lines_total
    if base is not None and total is not None:
        disc, ship, tax = (vals[k] or Decimal(0) for k in ("discount", "shipping", "tax_amount"))
        expected = base - disc + ship + tax
        if abs(expected - total) > TOL:
            hint = " No tax amount was found. Could it be missing?" if vals["tax_amount"] is None else ""
            r.failed("total_math", "Subtotal − discount + shipping + tax = total", "error",
                     f"Subtotal {fmt(base)} − discount {fmt(disc)} + shipping {fmt(ship)} + tax {fmt(tax)} "
                     f"= {fmt(expected)}, but the total says {fmt(total)} (difference {fmt(abs(expected - total))})." + hint,
                     "total")
        else:
            r.passed("total_math", "Subtotal − discount + shipping + tax = total")
    else:
        r.skipped("total_math", "Subtotal − discount + shipping + tax = total", "Needs a subtotal (or line amounts) and a total.")

    rate, tax = to_decimal(data.get("tax_rate")), vals["tax_amount"]
    if rate is not None and tax is not None and base is not None:
        exp_tax = (base - (vals["discount"] or Decimal(0))) * rate / 100
        if abs(exp_tax - tax) > max(Decimal("0.05"), abs(exp_tax) * Decimal("0.005")):
            r.failed("tax_rate", "Tax matches the stated rate", "warning",
                     f"{rate}% of the taxable amount is {fmt(exp_tax)}, but the invoice shows tax of {fmt(tax)}.", "tax_amount")
        else:
            r.passed("tax_rate", "Tax matches the stated rate")

    # ---- duplicates (the bug that started this whole project)
    num_n, ven_n = norm_invoice_number(data.get("invoice_number")), norm_vendor(data.get("vendor_name"))
    others = [k for k in known if k.get("id") != self_id]

    same_file = [k for k in others if file_hash and k.get("file_hash") == file_hash]
    if same_file:
        k = same_file[0]
        r.failed("dup_file", "File not uploaded before", "error",
                 f"This exact file was already uploaded as '{k.get('filename')}' ({_dec(k)}).", ref=k["id"])
    else:
        r.passed("dup_file", "File not uploaded before")

    if not (num_n and ven_n):
        r.skipped("dup_invoice", "Not a duplicate of an earlier invoice", "Needs a vendor name and invoice number.")
    else:
        exact, similar = [], []
        for k in others:
            kd = k.get("data") or {}
            kn, kv, kt = norm_invoice_number(kd.get("invoice_number")), norm_vendor(kd.get("vendor_name")), to_decimal(kd.get("total"))
            if (same_vendor(ven_n, kv) and kn == num_n) or (kn == num_n and total is not None and kt == total):
                exact.append(k)
            elif same_vendor(ven_n, kv) and total is not None and kt == total and _within_days(inv_d, kd.get("invoice_date")):
                similar.append(k)
        if exact:
            k = exact[0]
            r.failed("dup_invoice", "Not a duplicate of an earlier invoice", "error",
                     f"Looks like a duplicate of invoice {(k.get('data') or {}).get('invoice_number')} "
                     f"from '{(k.get('data') or {}).get('vendor_name')}' (file '{k.get('filename')}', {_dec(k)}).",
                     "invoice_number", ref=k["id"])
        elif similar:
            k = similar[0]
            r.failed("dup_invoice", "Not a duplicate of an earlier invoice", "warning",
                     f"Same vendor and same total ({fmt(total)}) within {SIMILAR_WINDOW_DAYS} days of invoice "
                     f"{(k.get('data') or {}).get('invoice_number')} ('{k.get('filename')}', {_dec(k)}), "
                     "but a different invoice number. Could be a re-issue.", "total", ref=k["id"])
        else:
            r.passed("dup_invoice", "Not a duplicate of an earlier invoice")

    # ---- cross-check against the PDF's own text
    if not textcheck.has_text_layer(doc_text):
        why = "Scan or photo: there is no text layer to compare the AI's reading against."
        for code, label in (("text_total", "Total appears in the document text"),
                            ("text_number", "Invoice number appears in the document text"),
                            ("text_vendor", "Vendor name appears in the document text")):
            r.skipped(code, label, why)
        text_ok = False
    else:
        text_ok = True
        t = textcheck.amount_in_text(total, doc_text)
        if t is None:
            r.skipped("text_total", "Total appears in the document text", "No usable total to look for.")
        elif t:
            r.passed("text_total", "Total appears in the document text")
        else:
            r.failed("text_total", "Total appears in the document text", "error",
                     f"The total {fmt(total)} doesn't appear anywhere in the document's text. "
                     "The AI may have misread or invented it.", "total")
        n = textcheck.invoice_number_in_text(data.get("invoice_number"), doc_text)
        if n is None:
            r.skipped("text_number", "Invoice number appears in the document text", "No invoice number to look for.")
        elif n:
            r.passed("text_number", "Invoice number appears in the document text")
        else:
            r.failed("text_number", "Invoice number appears in the document text", "warning",
                     f"Invoice number '{data.get('invoice_number')}' isn't in the document text.", "invoice_number")
        v = textcheck.vendor_in_text(data.get("vendor_name"), doc_text)
        if v is None:
            r.skipped("text_vendor", "Vendor name appears in the document text", "No vendor name to look for.")
        elif v:
            r.passed("text_vendor", "Vendor name appears in the document text")
        else:
            r.failed("text_vendor", "Vendor name appears in the document text", "warning",
                     f"Vendor name '{data.get('vendor_name')}' isn't in the document text.", "vendor_name")

    # ---- the AI's own doubts
    unc = data.get("uncertain_fields") or []
    if unc:
        for u in unc:
            r.failed("ai_unsure", "AI was confident in what it read", "warning",
                     f"The AI wasn't sure about {u['field']}: {u.get('reason') or 'no reason given'}.", u["field"])
    else:
        r.passed("ai_unsure", "AI was confident in what it read")

    # ---- is there *anything* independent backing the total?
    if not text_ok and r.outcome("total_math") != "pass":
        r.failed("verifiable", "Total can be verified independently", "warning",
                 "Nothing independent confirms the total: this is a scan and the amounts can't be reconciled. "
                 "Check the total against the document yourself.", "total")

    issues = [c for c in r.checks if c["outcome"] == "fail"]
    status = "review" if any(i["severity"] in ("error", "warning") for i in issues) else "ok"
    return {"status": status, "issues": issues, "checks": r.checks}


def _dec(k: dict) -> str:
    d = k.get("decision") or "pending"
    return {"approved": "already approved", "pending": "awaiting a decision"}.get(d, d)


def _within_days(d1: date | None, other) -> bool:
    d2, bad = parse_date(other)
    if d1 is None or d2 is None:
        return False
    return abs((d1 - d2).days) <= SIMILAR_WINDOW_DAYS
