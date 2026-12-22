"""Generate the sample invoices used for testing, plus ground_truth.json.

Usage:  python scripts/make_samples.py            (writes into ./samples)

All of these are invented companies and amounts. Dates are relative to today so the "stale
invoice" rule doesn't fire. `ground_truth.json` holds what a perfect reader would extract
(`extraction`) and what the tool *should* conclude (`expected_status`, `expected_codes`).
"""
from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

Q = Decimal("0.01")


def r2(x) -> Decimal:
    return Decimal(str(x)).quantize(Q, ROUND_HALF_UP)


def fmt(x, locale="us") -> str:
    s = f"{Decimal(x):,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".") if locale == "de" else s


def spec(**kw) -> dict:
    """Fill in subtotal / tax / total from the lines unless the sample overrides them on purpose."""
    s = dict(doc_type="invoice", title="INVOICE", currency="USD", locale="us", discount=0, shipping=0, tax_rate=None,
             po=None, due=None, stamp=None, number_label="Invoice No.", font="Helvetica", layout="left", extra=None)
    s.update(kw)
    s["lines"] = [(d, q, u, r2(Decimal(str(q)) * Decimal(str(u)))) for d, q, u in s["lines"]]
    sub = sum((a for *_, a in s["lines"]), Decimal(0))
    if "subtotal" in kw:
        s["subtotal"] = None if kw["subtotal"] is None else r2(kw["subtotal"])
    else:
        s["subtotal"] = sub
    base = s["subtotal"] if s["subtotal"] is not None else sub
    s["tax_amount"] = r2((base - Decimal(str(s["discount"]))) * Decimal(str(s["tax_rate"])) / 100) if s["tax_rate"] else None
    if "total" not in kw:
        s["total"] = base - Decimal(str(s["discount"])) + Decimal(str(s["shipping"])) + (s["tax_amount"] or 0)
    s["total"] = r2(s["total"])
    return s


def truth(s: dict, **override) -> dict:
    t = {
        "document_type": s["doc_type"], "contains_multiple_invoices": False, "vendor_name": s["vendor"],
        "vendor_tax_id": None, "invoice_number": s.get("number"), "po_number": s["po"],
        "invoice_date": s["date"].isoformat(), "due_date": s["due"].isoformat() if s["due"] else None,
        "currency": s["currency"] if s.get("show_currency", True) else None,
        "line_items": [{"description": d, "quantity": float(q), "unit_price": float(u), "amount": float(a)} for d, q, u, a in s["lines"]],
        "subtotal": float(s["subtotal"]) if s["subtotal"] is not None else None,
        "discount": float(s["discount"]) or None, "shipping": float(s["shipping"]) or None,
        "tax_rate": float(s["tax_rate"]) if s["tax_rate"] else None,
        "tax_amount": float(s["tax_amount"]) if s["tax_amount"] is not None else None,
        "total": float(s["total"]), "marked_as": [s["stamp"]] if s["stamp"] else [], "uncertain_fields": [], "notes": None,
    }
    t.update(override)
    return t


# ----------------------------------------------------------------------- PDFs
def draw_pdf(path: Path, s: dict) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    f = s["font"]
    fb = {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold"}[f]
    loc, cur = s["locale"], s["currency"]
    right_meta = s["layout"] == "right"
    sym = {"USD": "$", "GBP": "£", "INR": "Rs "}.get(cur, "") if s.get("show_currency", True) else ""
    suffix = f" {cur}" if cur == "EUR" else ""

    def money(x):
        return f"{sym}{fmt(x, loc)}{suffix}"

    c.setFont(fb, 20); c.drawString(50, H - 70, s["vendor"])
    c.setFont(f, 9)
    for i, ln in enumerate(s["address"]):
        c.drawString(50, H - 88 - i * 12, ln)
    c.setFont(fb, 24); c.drawRightString(W - 50, H - 70, s["title"])
    meta = [(s["number_label"], s.get("number")), ("Date", s["date_str"]), ("Due date", s["due_str"]), ("PO", s["po"])]
    mx = W - 230 if right_meta else 50
    my = H - 160
    c.setFont(f, 10)
    for label, val in meta:
        if val:
            c.setFont(f, 10); c.drawString(mx, my, f"{label}:"); c.setFont(fb, 10); c.drawString(mx + 85, my, str(val)); my -= 15
    c.setFont(f, 10); c.drawString(W - 230 if not right_meta else 50, H - 160, "Bill to: Riverton City Council")
    c.drawString(W - 230 if not right_meta else 50, H - 175, "Accounts Payable, 1 Civic Way")

    y = H - 260
    c.setFont(fb, 10)
    c.drawString(50, y, "Description"); c.drawRightString(340, y, "Qty"); c.drawRightString(430, y, "Unit price"); c.drawRightString(W - 50, y, "Amount")
    c.line(50, y - 4, W - 50, y - 4)
    y -= 20
    c.setFont(f, 10)
    for d, q, u, a in s["lines"]:
        c.drawString(50, y, d); c.drawRightString(340, y, f"{q:g}"); c.drawRightString(430, y, money(u)); c.drawRightString(W - 50, y, money(a))
        y -= 18
    y -= 10
    c.line(330, y + 12, W - 50, y + 12)
    rows = []
    if s["subtotal"] is not None:
        rows.append(("Subtotal", s["subtotal"]))
    if s["discount"]:
        rows.append(("Discount", -Decimal(str(s["discount"]))))
    if s["shipping"]:
        rows.append(("Shipping", s["shipping"]))
    if s["tax_amount"] is not None:
        rows.append((s["tax_label"] % s["tax_rate"] if "%" in s.get("tax_label", "") else f"Tax ({s['tax_rate']}%)", s["tax_amount"]))
    for label, val in rows:
        c.drawString(340, y, label); c.drawRightString(W - 50, y, money(val)); y -= 16
    c.setFont(fb, 12); c.drawString(340, y - 4, s.get("total_label", "TOTAL DUE")); c.drawRightString(W - 50, y - 4, money(s["total"]))
    if s.get("extra"):
        c.setFont(f, 9)
        for i, ln in enumerate(s["extra"]):
            c.drawString(50, y - 40 - i * 12, ln)
    if s["stamp"]:
        c.saveState(); c.translate(W / 2 - 60, H / 2); c.rotate(25); c.setFillColorRGB(.8, .1, .1); c.setFont("Helvetica-Bold", 36)
        c.drawString(0, 0, s["stamp"]); c.restoreState()
    c.setFont(f, 8); c.drawString(50, 40, s.get("footer", "Thank you for your business."))
    c.showPage(); c.save()


def draw_statement(path: Path, today: date) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 20); c.drawString(50, H - 70, "Acme Office Supplies Ltd.")
    c.setFont("Helvetica-Bold", 22); c.drawRightString(W - 50, H - 70, "STATEMENT OF ACCOUNT")
    c.setFont("Helvetica", 10); c.drawString(50, H - 110, f"Statement date: {today.strftime('%d %B %Y')}")
    y = H - 160
    for num, d, amt in (("INV-1042", today - timedelta(30), "145.24"), ("INV-1057", today - timedelta(25), "145.24"), ("INV-1066", today - timedelta(9), "310.00")):
        c.drawString(50, y, num); c.drawString(200, y, d.strftime("%d/%m/%Y")); c.drawRightString(W - 50, y, amt); y -= 18
    c.setFont("Helvetica-Bold", 12); c.drawString(340, y - 10, "BALANCE OUTSTANDING"); c.drawRightString(W - 50, y - 10, "600.48")
    c.showPage(); c.save()


# ----------------------------------------------------------------------- scan
def _font(size, bold=False):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else ""),
              "/Library/Fonts/Arial%s.ttf" % (" Bold" if bold else ""), "C:/Windows/Fonts/arial%s.ttf" % ("bd" if bold else "")):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def draw_scan(path: Path, s: dict) -> None:
    """Draw the invoice as an image, then make it look like a bad phone scan: tilt, shadow, noise, blur."""
    W, H = 1240, 1754
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.text((80, 90), s["vendor"], font=_font(46, True), fill="black")
    for i, ln in enumerate(s["address"]):
        d.text((80, 150 + i * 30), ln, font=_font(22), fill="#333")
    d.text((W - 80, 100), s["title"], font=_font(54, True), fill="black", anchor="ra")
    y = 300
    for label, val in (("Invoice No.", s["number"]), ("Date", s["date_str"]), ("Due", s["due_str"])):
        d.text((80, y), f"{label}: {val}", font=_font(26), fill="black"); y += 40
    y = 520
    d.text((80, y), "Description", font=_font(24, True), fill="black")
    for x, t in ((760, "Qty"), (950, "Unit"), (1160, "Amount")):
        d.text((x, y), t, font=_font(24, True), fill="black", anchor="ra")
    d.line((80, y + 38, W - 80, y + 38), fill="black", width=2)
    y += 70
    for desc, q, u, a in s["lines"]:
        d.text((80, y), desc, font=_font(24), fill="black")
        for x, t in ((760, f"{q:g}"), (950, fmt(u)), (1160, fmt(a))):
            d.text((x, y), t, font=_font(24), fill="black", anchor="ra")
        y += 46
    y += 30
    for label, val in (("Subtotal", s["subtotal"]), (f"VAT {s['tax_rate']}%", s["tax_amount"])):
        d.text((800, y), label, font=_font(24), fill="black"); d.text((1160, y), fmt(val), font=_font(24), fill="black", anchor="ra"); y += 40
    d.text((800, y + 10), "TOTAL", font=_font(30, True), fill="black"); d.text((1160, y + 10), f"{s['currency']} {fmt(s['total'])}", font=_font(30, True), fill="black", anchor="ra")
    img = img.rotate(2.6, expand=True, fillcolor=(236, 233, 226), resample=Image.BICUBIC)
    rnd = random.Random(7)
    img = ImageChops.multiply(img, Image.linear_gradient("L").resize(img.size).point(lambda v: 170 + v // 4).convert("RGB"))
    noise = Image.effect_noise(img.size, 18).convert("RGB")
    img = Image.blend(img, ImageChops.multiply(img, noise.point(lambda v: 200 + v // 5)), 0.5)
    img = img.filter(ImageFilter.GaussianBlur(1.1))
    img.save(path, "PNG")


# ----------------------------------------------------------------------- build
def build_all(out: Path, today: date | None = None) -> dict:
    today = today or date.today()
    out.mkdir(parents=True, exist_ok=True)
    gt: dict = {}
    acme_addr = ["Acme Office Supplies Ltd.", "88 Commerce Road, Springfield", "Tax ID 12-3456789"]

    def dates(s, days_ago, terms=30, loc="us"):
        s["date"] = today - timedelta(days=days_ago)
        s["due"] = s["date"] + timedelta(days=terms) if terms else None
        f = (lambda d: d.strftime("%d.%m.%Y")) if loc == "de" else (lambda d: d.strftime("%d %b %Y"))
        s["date_str"], s["due_str"] = f(s["date"]), f(s["due"]) if s["due"] else None
        return s

    def add(name, s, expected_status, codes, tests, **override):
        gt[name] = {"tests": tests, "expected_status": expected_status, "expected_codes": codes, "extraction": truth(s, **override)}

    # 01 clean
    s1 = dates(spec(vendor="Acme Office Supplies Ltd.", address=acme_addr, number="INV-1042", po="PO-5521", tax_rate=8, tax_label="Sales tax (%s%%)",
                    lines=[("A4 copy paper (ream)", 5, 4.50), ("Toner cartridge, black", 2, 49.99), ("Stapler, heavy duty", 1, 12.00)]), 20)
    draw_pdf(out / "01_clean_acme_inv1042.pdf", s1)
    add("01_clean_acme_inv1042.pdf", s1, "ok", [], "Baseline: a clean digital invoice should be Looks safe.")

    # 02 same invoice re-sent, different layout and a sloppier number
    s2 = dates(spec(vendor="Acme Office Supplies Ltd.", address=acme_addr, number="INV 1042", po="PO-5521", tax_rate=8, tax_label="Sales tax (%s%%)",
                    lines=[("A4 copy paper (ream)", 5, 4.50), ("Toner cartridge, black", 2, 49.99), ("Stapler, heavy duty", 1, 12.00)],
                    layout="right", font="Times-Roman", footer="Re-sent at your request."), 20)
    draw_pdf(out / "02_duplicate_of_01.pdf", s2)
    add("02_duplicate_of_01.pdf", s2, "review", ["dup_invoice"], "The bug that started this: the same invoice sent again with a different layout and number 'INV 1042'. Upload after 01.")

    # 03 printed total is wrong
    s3 = dates(spec(vendor="Brightline Cleaning Services", address=["Brightline Cleaning Services", "4 Mill Lane"], number="BC-7781", tax_rate=10, tax_label="VAT (%s%%)",
                    lines=[("Office deep clean (monthly)", 1, 950.00), ("Window cleaning", 1, 300.00)], total=1475.00), 12)
    draw_pdf(out / "03_wrong_total_brightline.pdf", s3)
    add("03_wrong_total_brightline.pdf", s3, "review", ["total_math"], "The supplier's own total is wrong (should be 1,375.00, says 1,475.00). The AI reads it correctly; only the arithmetic check can catch it.")

    # 04 German / euro formatting
    s4 = dates(spec(vendor="Müller Werkzeug GmbH", address=["Müller Werkzeug GmbH", "Industriestraße 12, 70173 Stuttgart"], number="2026-0457", number_label="Rechnung Nr.",
                    title="RECHNUNG", currency="EUR", locale="de", tax_rate=19, tax_label="MwSt %s%%", total_label="Gesamtbetrag",
                    lines=[("Akkuschrauber Set", 2, 1250.00), ("Bohrer 10er Pack", 10, 18.50)]), 37, loc="de")
    draw_pdf(out / "04_german_euro_format.pdf", s4)
    add("04_german_euro_format.pdf", s4, "ok", [], "1.234,50 number format and dd.mm.yyyy dates. A reader that mixes up separators will get totals wrong.")

    # 05 scan
    s5 = dates(spec(vendor="Harbour Freight & Logistics", address=["Harbour Freight & Logistics", "Dock 7, Port Road"], number="FL-20931", currency="USD", tax_rate=5,
                    tax_label="VAT %s%%", lines=[("Pallet transport, Zone 2", 4, 180.00), ("Fuel surcharge", 1, 64.00), ("Insurance", 1, 35.50)]), 9)
    draw_scan(out / "05_scan_skewed_harbour.png", s5)
    add("05_scan_skewed_harbour.png", s5, "ok", [], "Tilted, shadowed, noisy scan. No text layer, so only the arithmetic can vouch for it. Misreads here usually surface as a total_math error.")

    # 06 credit note
    s6 = dates(spec(vendor="Acme Office Supplies Ltd.", address=acme_addr, number="CN-0077", doc_type="credit_note", title="CREDIT NOTE", number_label="Credit note",
                    tax_rate=8, tax_label="Sales tax (%s%%)", lines=[("Toner cartridge, black (returned)", -1, 49.99)]), 5)
    draw_pdf(out / "06_credit_note_acme.pdf", s6)
    add("06_credit_note_acme.pdf", s6, "review", ["doc_type", "positive_total"], "A credit note must never be paid as if it were an invoice.")

    # 07 statement
    draw_statement(out / "07_statement_of_account.pdf", today)
    gt["07_statement_of_account.pdf"] = {"tests": "A statement lists invoices already handled. Paying from it risks double payment.", "expected_status": "review", "expected_codes": ["doc_type"],
        "extraction": {"document_type": "statement", "contains_multiple_invoices": False, "vendor_name": "Acme Office Supplies Ltd.", "vendor_tax_id": None, "invoice_number": None,
                       "po_number": None, "invoice_date": (today).isoformat(), "due_date": None, "currency": None, "line_items": [], "subtotal": None, "discount": None, "shipping": None,
                       "tax_rate": None, "tax_amount": None, "total": 600.48, "marked_as": [], "uncertain_fields": [], "notes": None}}

    # 08 messy: no number, no currency, no due date, no subtotal
    s8 = dates(spec(vendor="J. Patel Electricals", address=["J. Patel Electricals", "Unit 3, Back Lane"], number=None, show_currency=False, subtotal=None,
                    lines=[("Labour (3 hrs)", 3, 45.00), ("Replacement fuse board", 1, 62.50)], total_label="Total", footer="Cash or cheque. Thanks!"), 3, terms=0)
    draw_pdf(out / "08_messy_patel_missing_fields.pdf", s8)
    add("08_messy_patel_missing_fields.pdf", s8, "review", ["required", "currency"], "No invoice number, no currency, no due date. The tool must say what's missing rather than invent values.")

    # 09 reminder stamp
    s9 = dates(spec(vendor="Northwind Catering", address=["Northwind Catering", "12 Harvest Street"], number="NC-3310", tax_rate=0, tax_label="Tax", stamp="REMINDER",
                    lines=[("Civic reception catering, 40 guests", 40, 22.50)]), 45)
    draw_pdf(out / "09_reminder_stamp_northwind.pdf", s9)
    add("09_reminder_stamp_northwind.pdf", s9, "review", ["stamps"], "A REMINDER stamp usually means you've already been sent this invoice once.")

    # 10 same vendor, same amount, new number, days later
    s10 = dates(spec(vendor="Acme Office Supplies Ltd.", address=acme_addr, number="INV-1057", po="PO-5530", tax_rate=8, tax_label="Sales tax (%s%%)",
                     lines=[("A4 copy paper (ream)", 5, 4.50), ("Toner cartridge, black", 2, 49.99), ("Stapler, heavy duty", 1, 12.00)]), 18)
    draw_pdf(out / "10_same_amount_new_number.pdf", s10)
    add("10_same_amount_new_number.pdf", s10, "review", ["dup_invoice"], "Different number but identical vendor, total and near date. Might be a re-issue; flagged as a warning, not an error. Upload after 01.")

    (out / "ground_truth.json").write_text(json.dumps(gt, indent=2, ensure_ascii=False), encoding="utf-8")
    return gt


if __name__ == "__main__":
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "samples"
    g = build_all(dest)
    print(f"Wrote {len(g)} samples + ground_truth.json to {dest}")
