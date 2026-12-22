"""Parsing and normalisation helpers.

Everything that turns messy strings (vendor names, invoice numbers, amounts, dates)
into comparable values lives here, so the validation rules stay readable.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

_COMPANY_SUFFIXES = {
    "ltd", "limited", "llc", "inc", "incorporated", "corp", "corporation", "co",
    "company", "pvt", "private", "plc", "gmbh", "llp", "lp", "pty", "sa", "bv", "ag",
}

TEXT_FIELDS = ("vendor_name", "vendor_tax_id", "invoice_number", "po_number", "notes")
DATE_FIELDS = ("invoice_date", "due_date")
MONEY_FIELDS = ("subtotal", "discount", "shipping", "tax_amount", "total")
NUMBER_FIELDS = MONEY_FIELDS + ("tax_rate",)
LINE_NUMBER_KEYS = ("quantity", "unit_price", "amount")
DOCUMENT_TYPES = ("invoice", "credit_note", "statement", "receipt", "purchase_order", "quote", "other")


# ---------------------------------------------------------------- names / ids
def norm_vendor(name) -> str:
    """'Acme Supplies Ltd.' -> 'acme supplies' (case, punctuation, legal suffix removed)."""
    if not name:
        return ""
    s = re.sub(r"[^\w\s]", " ", str(name).lower())
    return " ".join(t for t in s.split() if t not in _COMPANY_SUFFIXES)


def norm_invoice_number(num) -> str:
    """'INV-0042' / 'inv 42' -> 'inv42'. Case, separators and leading zeros ignored."""
    if not num:
        return ""
    s = re.sub(r"[^a-z0-9]", "", str(num).lower())
    return re.sub(r"^([a-z]*)0+(?=\d)", r"\1", s)


# -------------------------------------------------------------------- numbers
def parse_number_token(tok: str) -> Decimal | None:
    """Parse a number as printed on a document: handles 1,234.50 / 1.234,50 / 1,23,456.00 / (12.00)."""
    tok = tok.strip()
    if not tok:
        return None
    neg = (tok.startswith("(") and tok.endswith(")")) or tok.startswith("-")
    # Only currency symbols, spaces, brackets and signs may surround the digits. Letters are NOT
    # silently dropped: "12O.50" (letter O) or "about 145" must be flagged, not turned into a number.
    t = re.sub(r"[\s\u00a0\u202f$€£¥₹()+\-']", "", tok)
    if not re.fullmatch(r"[\d.,]+", t) or not re.search(r"\d", t):
        return None
    last_dot, last_comma = t.rfind("."), t.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        dec = "." if last_dot > last_comma else ","
        thou = "," if dec == "." else "."
        t = t.replace(thou, "").replace(dec, ".")
    elif last_dot >= 0 or last_comma >= 0:
        sep = "." if last_dot >= 0 else ","
        parts = t.split(sep)
        if len(parts) > 2:                      # 1.234.567 -> thousands separators
            t = "".join(parts)
        else:
            whole, frac = parts
            # "1,234" is far more likely one thousand two hundred... than 1.234
            if len(frac) == 3 and 1 <= len(whole) <= 3 and whole != "0":
                t = whole + frac
            else:
                t = whole + "." + frac
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return -d if neg else d


def to_decimal(v) -> Decimal | None:
    """Best-effort conversion of a stored/typed value to Decimal; None if empty or not a number."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    if isinstance(v, str):
        return parse_number_token(v)
    return None


def num_or_raw(v):
    """Number -> float; empty -> None; unparseable text stays text so validation can flag it."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    d = to_decimal(v)
    if d is None:
        return str(v).strip()[:100]
    return float(d)


def parse_date(v) -> tuple[date | None, bool]:
    """Returns (date, is_bad). Empty -> (None, False). Non-ISO text -> (None, True)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None, False
    try:
        return date.fromisoformat(str(v).strip()), False
    except ValueError:
        return None, True


# --------------------------------------------------------- whole-record clean
def _txt(v, limit=500):
    if v is None:
        return None
    s = str(v).strip()
    return s[:limit] if s else None


def normalize_data(raw: dict) -> dict:
    """Coerce model output (or a clerk's edits) into the one shape the rest of the app uses."""
    raw = raw or {}
    out: dict = {}
    dt = _txt(raw.get("document_type"), 40)
    out["document_type"] = dt.lower().replace(" ", "_") if dt else None
    for f in TEXT_FIELDS:
        out[f] = _txt(raw.get(f), 2000 if f == "notes" else 200)
    for f in DATE_FIELDS:
        out[f] = _txt(raw.get(f), 40)
    cur = _txt(raw.get("currency"), 10)
    out["currency"] = cur.upper() if cur else None
    for f in NUMBER_FIELDS:
        out[f] = num_or_raw(raw.get(f))

    lines = []
    for item in (raw.get("line_items") or [])[:200]:
        if not isinstance(item, dict):
            continue
        line = {"description": _txt(item.get("description"), 300)}
        for k in LINE_NUMBER_KEYS:
            line[k] = num_or_raw(item.get(k))
        if any(v is not None for v in line.values()):
            lines.append(line)
    out["line_items"] = lines

    out["contains_multiple_invoices"] = bool(raw.get("contains_multiple_invoices"))
    out["marked_as"] = [s for s in (_txt(x, 60) for x in (raw.get("marked_as") or [])[:10]) if s]
    unc = []
    for u in (raw.get("uncertain_fields") or [])[:30]:
        if isinstance(u, dict) and _txt(u.get("field"), 60):
            unc.append({"field": _txt(u.get("field"), 60), "reason": _txt(u.get("reason"), 300) or ""})
    out["uncertain_fields"] = unc
    return out
