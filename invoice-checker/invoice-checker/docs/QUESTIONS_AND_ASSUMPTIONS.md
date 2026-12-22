# Questions & Assumptions

The council is a real customer with real constraints, and I can't wait for every answer. For each question: why it matters, what
I would ask, and what I **assumed** so I could carry on. Each assumption says where it shows up in the tool, so it can be changed
quickly once someone answers.

## What "done" looks like

| # | Question for the council | Why it matters | What I assumed | Where it lives |
|---|---|---|---|---|
| 1 | What does "safe to approve" mean to you? Just correct reading, or also a match to a PO or a known vendor? | It defines the whole product. | Safe = it's an invoice, the maths adds up, it isn't a duplicate, the AI isn't unsure, and the key numbers can be confirmed independently. **Not** a guarantee, and no PO or vendor match. A human always approves. | `app/validate.py` |
| 2 | How do you define a duplicate? | The incident that started this. | Same vendor + same invoice number (ignoring case, punctuation, leading zeros, "Ltd/Limited", small vendor typos), or same invoice number and total with a misread vendor, or the identical file. Softer *warning*: same vendor + same total within 7 days, different number. | `validate.py` (`dup_*` checks, `SIMILAR_WINDOW_DAYS`) |
| 3 | When a clerk fixes an invoice and it is re-submitted by the supplier, is that a duplicate? | Affects false alarms. | Rejected invoices don't count as "earlier invoices", so re-uploading a corrected one isn't flagged against the rejected one. | `store.comparables()` |
| 4 | What should happen with credit notes, statements, receipts, quotes and POs? | They look like invoices but must not be paid like one. | They are flagged as errors ("not an invoice") instead of being read as an invoice. | `doc_type` check |
| 5 | Are some files bundles (several invoices in one PDF)? | Totals and duplicates break. | One invoice per file. The AI is asked to say if there are several, and that is an error. | `single_invoice` check |

## Inputs

| # | Question | Assumption |
|---|---|---|
| 6 | Which formats, and how bad are the scans? | PDF (digital or scanned) and PNG/JPG/WEBP photos, up to 10 MB, max 20 pages. Phone photos are straightened and shrunk first. |
| 7 | Which currencies, languages and number formats? | Multi-currency; mixed formats such as `1,234.50`, `1.234,50`, `1,23,456.00`. The tool never converts currency. Non-English invoices are best-effort. |
| 8 | Date formats? Is `03/04/2026` 3 April or 4 March? | Ambiguous dates are reported by the AI as "unsure", which forces a review. The tool needs ISO dates internally. |
| 9 | Tax: VAT/GST/sales tax, per line or per invoice? | Only the invoice-level tax amount and rate are modelled. Per-line tax is not. |
| 10 | Do invoices always have line items? | No. If lines are missing the maths can still be checked from subtotal + tax = total; if neither is possible on a scan, the tool says nothing independent backs the total and asks for review. |

## People, privacy and process

| # | Question | Assumption |
|---|---|---|
| 11 | May invoices (supplier names, bank details, amounts) be sent to an external AI service? Any data-residency or retention rules? | Yes for this prototype (Anthropic's API). A real deployment needs a data-processing agreement, a decision on retention, and possibly a regional or private deployment. Uploaded files are kept on the server's disk with no deletion policy. **This is the question I'd most want answered.** |
| 12 | Who uses it, and how many invoices a day? | A handful of clerks, hundreds per week, one at a time. 10 to 30 s per invoice is fine; no batch queue needed. |
| 13 | How do users sign in, and who is accountable for an approval? | Prototype has one optional shared password and no user identity. The audit trail records what happened and when, but not who. Production needs SSO and named users. |
| 14 | What happens after "approve"? | Nothing automatic. It records the decision. Exporting to the payment system is a next step. |
| 15 | Is there a purchase-order or vendor list to match against? | No. `po_number` is captured but not matched. Vendor names are free text. |
| 16 | Should high-value invoices need a second approver? | Not in this version; flagged under next steps. |
| 17 | What is the cost of a missed error versus a false alarm? | I assumed a missed error (another double payment) is far worse than a clerk spending ten seconds on a false alarm, so the tool errs toward "needs review". |

## Questions to ask later (not blocking)

- Do suppliers change bank details? (A classic fraud signal; not checked.)
- Are there invoices in foreign languages or scripts the clerks can't read themselves?
- How long must the original documents and decisions be kept, and who may see them?
- Is there an accessibility requirement for the clerk screen?
