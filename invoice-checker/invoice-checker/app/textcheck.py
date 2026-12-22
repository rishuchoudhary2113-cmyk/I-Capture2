"""Independent cross-check: do the AI's numbers actually appear in the document's own text?

Digital PDFs carry a text layer that does not depend on the AI at all. If the model says the
total is 1,180.00 but no such number exists anywhere in the PDF text, the model got it wrong
(or invented it). Scans/photos have no text layer, so this check is skipped for them.
"""
from __future__ import annotations

import io
import re
from decimal import Decimal

from pypdf import PdfReader

from .normalize import norm_vendor, parse_number_token, to_decimal

MIN_TEXT_CHARS = 40
_NUM_RE = re.compile(r"\(?-?\d[\d.,]*\d\)?|\d")
_DATE_RE = re.compile(r"\b\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\b")


class PdfProblem(ValueError):
    """The PDF can't be used (encrypted, corrupt, too long)."""


def extract_pdf_text(data: bytes, max_pages: int = 20) -> str:
    """Return the PDF's text layer ('' if none). Raises PdfProblem for unusable files."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfProblem("The PDF is password-protected. Remove the password and upload it again.")
        if len(reader.pages) > max_pages:
            raise PdfProblem(f"The PDF has {len(reader.pages)} pages (limit {max_pages}). Upload one invoice at a time.")
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    except PdfProblem:
        raise
    except Exception as exc:  # corrupt file
        raise PdfProblem("That PDF could not be opened. It may be corrupt.") from exc


def has_text_layer(text: str | None) -> bool:
    return bool(text) and len(text.strip()) >= MIN_TEXT_CHARS


def numbers_in_text(text: str) -> set[Decimal]:
    """All numbers printed in the text, as absolute Decimals. Dates are removed first."""
    text = _DATE_RE.sub(" ", text)
    out = set()
    for tok in _NUM_RE.findall(text):
        d = parse_number_token(tok)
        if d is not None:
            out.add(abs(d))
    return out


def amount_in_text(value, text: str) -> bool | None:
    """True/False if we can tell, None if value isn't a usable number."""
    d = to_decimal(value)
    if d is None:
        return None
    return abs(d) in numbers_in_text(text)


def _alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def invoice_number_in_text(num, text: str) -> bool | None:
    if not num:
        return None
    n = _alnum(str(num))
    if not n:
        return None
    if len(n) >= 4:
        return n in _alnum(text)
    pat = r"(?<![A-Za-z0-9])" + re.escape(str(num).strip()) + r"(?![A-Za-z0-9])"
    return re.search(pat, text) is not None


def vendor_in_text(name, text: str) -> bool | None:
    tokens = norm_vendor(name).split()
    if not tokens:
        return None
    low = text.lower()
    found = sum(1 for t in tokens if t in low)
    return found / len(tokens) >= 0.5
