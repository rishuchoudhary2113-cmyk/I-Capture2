# Verification log

This log keeps two things apart on purpose:

- **Part A** is what was actually run: the checks, on real PDFs and images, using a *perfect* reader standing in for the AI. It proves the
  checking logic works. It says nothing about how well the AI reads.
- **Part B** is the real AI on messy invoices. **It has not been filled in yet**, because it needs your API key. It is the part reviewers care about most.

---

## Part A: the checks (run, all passing)

`python -m pytest -q` runs 121 tests (normalising, every validation rule, PDF text cross-check, the Claude call against a stand-in client, and the
full upload → edit → approve/reject flow through the HTTP API). The UI was also driven in a simulated browser (jsdom) against the running server:
open an invoice, tick the acknowledgement, type a reason, edit a field and save, add and remove a line, approve, and confirm that a vendor name
containing `<img onerror=...>` is shown as text and not executed.

### A1. Each sample, read by a perfect reader

Generated with `python scripts/make_samples.py`. "Checks that fired" are errors and warnings only.

| Sample | What it tests | Expected | Tool said | Checks that fired |
|---|---|---|---|---|
| 01_clean_acme_inv1042.pdf | Baseline clean digital invoice | Looks safe | Looks safe | none |
| 02_duplicate_of_01.pdf | Same invoice re-sent, different layout, number written `INV 1042` | Needs review | Needs review | `dup_invoice` (error) |
| 03_wrong_total_brightline.pdf | Supplier's own total is wrong (1,475.00 vs 1,375.00) | Needs review | Needs review | `total_math` (error) |
| 04_german_euro_format.pdf | `1.234,50` numbers, `dd.mm.yyyy` dates, EUR | Looks safe | Looks safe | none |
| 05_scan_skewed_harbour.png | Tilted, shadowed, noisy scan, no text layer | Looks safe | Looks safe | none (text checks skipped; arithmetic reconciles) |
| 06_credit_note_acme.pdf | Credit note must not be paid | Needs review | Needs review | `doc_type`, `positive_total` (errors) |
| 07_statement_of_account.pdf | Statement lists invoices already handled | Needs review | Needs review | `doc_type`, `required`, `currency` |
| 08_messy_patel_missing_fields.pdf | No invoice number, no currency symbol, no due date | Needs review | Needs review | `required` (error), `currency` |
| 09_reminder_stamp_northwind.pdf | REMINDER stamp | Needs review | Needs review | `stamps` (warning) |
| 10_same_amount_new_number.pdf | Same vendor, total, near date, new number | Needs review | Needs review | `dup_invoice` (warning, not error) |

### A2. Simulated AI misreads

Starting from a correct extraction and corrupting one value, as a misreading AI might:

| Simulated misread | Document | Caught by |
|---|---|---|
| Total `145.24` read as `154.24` (digits swapped) | 01 (digital PDF) | `text_total` (not in the PDF) and `total_math` |
| Invoice number `INV-1042` read as `INV-1024` | 01 | `text_number` |
| Vendor read as an unrelated name | 01 | `text_vendor` |
| Total `860.48` read as `880.48` (6 → 8) | 05 (scan) | `total_math` |
| Line amount `720.00` read as `120.00` | 05 (scan) | `line_math` and `lines_sum` |

### A3. Failure modes found and fixed while testing

- A clerk typing `about 145` or `12O.50` (letter O) into a money field was silently turned into `145` / `12.50`. The parser now rejects any letters, so the
  field is flagged as "not a valid number" instead.
- Dates printed in the PDF (`15.11.2026`) could be mistaken for amounts by the text cross-check; dates are now removed before looking for numbers.

### A4. What this does not show

- That the AI reads invoices well. Everything above uses a stand-in reader.
- That the screen looks right or the embedded PDF viewer works in a real browser. DOM behaviour was tested, not appearance.
- That it works on a free host, or under many users at once.
- That a hostile invoice can't trick the live model. The design keeps the verdict out of the model's hands, but that was not tested against the real model.
- The ten samples are synthetic and "clean" apart from the tilted scan. Real invoices will be messier.

---

## Part B: the real AI on messy invoices (**TO COMPLETE**)

### B1. Run the samples

```bash
# fresh server with your key; the script refuses to run on a non-empty database
export ANTHROPIC_API_KEY=sk-ant-...
python -m flask --app app.main run
python scripts/run_samples_live.py http://127.0.0.1:5000 --out docs/LIVE_RUN_RESULTS.md
```

Paste or link the resulting table here. It lists, per sample, every field the AI read differently from the known-correct value, and whether the tool's verdict matched.

### B2. Add your own messy invoices (the brief asks for 5 or more, including messy ones)

Use real-looking examples that aren't in the samples: a phone photo taken at an angle, a crumpled or low-resolution scan, a handwritten
amount or correction, an invoice in another language, a multi-page invoice, one with a stamp or a strike-through, one with two different totals.

| # | Invoice (describe it) | What the AI got wrong (field, said vs actual) | What the tool said | How I checked it |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |

### B3. What surprised me / what I'd change

**TO COMPLETE.** Look in particular for (a) anything the AI got wrong that the tool still marked "Looks safe" (the dangerous case; describe it and the fix),
and (b) things marked "Needs review" that were fine (false alarms) and whether a rule is too strict.
