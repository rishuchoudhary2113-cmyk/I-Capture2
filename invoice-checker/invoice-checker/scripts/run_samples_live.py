"""Upload every sample invoice to a running Invoice Checker and write an honest comparison:
what the AI extracted vs the known-correct values, and the tool's verdict vs the expected verdict.

    python scripts/run_samples_live.py http://127.0.0.1:8000
    python scripts/run_samples_live.py https://your-app.onrender.com --password SECRET --out docs/LIVE_RUN_RESULTS.md

Use a FRESH server/database: re-uploading samples that are already stored will (correctly) be flagged as duplicates.
Standard library only.
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["document_type", "vendor_name", "invoice_number", "invoice_date", "due_date", "currency",
          "subtotal", "discount", "shipping", "tax_rate", "tax_amount", "total"]


def request(url, *, data=None, headers=None, auth=None):
    headers = dict(headers or {})
    if auth:
        headers["Authorization"] = "Basic " + base64.b64encode(f"user:{auth}".encode()).decode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {"error": str(e)}


def upload(base, path: Path, auth):
    boundary = uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return request(f"{base}/api/invoices", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, auth=auth)


def same(a, b) -> bool:
    if not a and not b:
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 0.005
    return str(a).strip().lower() == str(b).strip().lower()


def diffs(got: dict, want: dict) -> list[str]:
    out = [f"{f}: AI said {got.get(f)!r}, correct is {want.get(f)!r}" for f in FIELDS if not same(got.get(f), want.get(f))]
    gl, wl = got.get("line_items") or [], want.get("line_items") or []
    if len(gl) != len(wl):
        out.append(f"line_items: AI found {len(gl)} lines, correct is {len(wl)}")
    else:
        for i, (g, w) in enumerate(zip(gl, wl), 1):
            for k in ("quantity", "unit_price", "amount"):
                if not same(g.get(k), w.get(k)):
                    out.append(f"line {i} {k}: AI said {g.get(k)!r}, correct is {w.get(k)!r}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--password")
    ap.add_argument("--samples", default=str(ROOT / "samples"))
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true", help="run even if the server already holds invoices")
    a = ap.parse_args()
    base, samples = a.url.rstrip("/"), Path(a.samples)
    truth = json.loads((samples / "ground_truth.json").read_text(encoding="utf-8"))

    st, existing = request(f"{base}/api/invoices", auth=a.password)
    if st != 200:
        sys.exit(f"Could not reach {base} ({st}: {existing.get('error')})")
    if existing["invoices"] and not a.force:
        sys.exit(f"The server already holds {len(existing['invoices'])} invoice(s); duplicates would distort the result. Use a fresh server or --force.")

    rows, ok_verdicts, total_diffs = [], 0, 0
    for name in sorted(truth):
        print(f"Uploading {name} ...", file=sys.stderr)
        st, inv = upload(base, samples / name, a.password)
        want = truth[name]
        if st != 201:
            rows.append(f"| {name} | upload failed: {inv.get('error')} | {want['expected_status']} | ✗ | | |")
            continue
        d = diffs(inv["extracted"], want["extraction"])
        flags = sorted({i["code"] for i in inv["issues"] if i["severity"] in ("error", "warning")})
        missing = [c for c in want["expected_codes"] if c not in flags]
        verdict_ok = inv["status"] == want["expected_status"] and not missing
        ok_verdicts += verdict_ok
        total_diffs += len(d)
        rows.append(f"| {name} | {inv['status']} | {want['expected_status']} | {'✓' if verdict_ok else '✗'} | "
                    f"{'<br>'.join(d) if d else 'none'} | {', '.join(flags) or 'none'} |")

    md = ["## Live run against the real AI", "",
          f"Server: {base}. Samples: {len(truth)}. Verdict matched expectation on **{ok_verdicts}/{len(truth)}**; "
          f"AI extraction differences vs known-correct values: **{total_diffs}**.", "",
          "| Sample | Tool verdict | Expected | OK | Where the AI's reading differed from the truth | Checks that fired |",
          "|---|---|---|---|---|---|", *rows, ""]
    text = "\n".join(md)
    print(text)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"\nWritten to {a.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
