"""Tiny SQLite store. One file, no server, enough for a single-team review queue."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    doc_text TEXT,
    extracted_json TEXT NOT NULL,      -- exactly what the AI returned (after type cleanup)
    data_json TEXT NOT NULL,           -- current values (AI + clerk edits)
    checks_json TEXT NOT NULL,
    status TEXT NOT NULL,              -- ok | review
    decision TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    decided_at TEXT,
    decision_note TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_invoice ON events(invoice_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    @staticmethod
    def _inflate(row) -> dict:
        d = dict(row)
        d["extracted"] = json.loads(d.pop("extracted_json"))
        d["data"] = json.loads(d.pop("data_json"))
        d["checks"] = json.loads(d.pop("checks_json"))
        d["issues"] = [c for c in d["checks"] if c["outcome"] == "fail"]
        return d

    def create(self, *, id, filename, mime, file_hash, doc_text, extracted, data, checks, status):
        with self.conn() as c:
            c.execute(
                "INSERT INTO invoices (id, filename, mime, file_hash, uploaded_at, doc_text, extracted_json,"
                " data_json, checks_json, status) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (id, filename, mime, file_hash, now(), (doc_text or "")[:200_000], json.dumps(extracted),
                 json.dumps(data), json.dumps(checks), status),
            )
        self.add_event(id, "uploaded", {"filename": filename})

    def get(self, id) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM invoices WHERE id=?", (id,)).fetchone()
        return self._inflate(row) if row else None

    def update(self, id, *, data=None, checks=None, status=None, decision=None, decided_at=None, note=None):
        sets, args = [], []
        for col, val in (("data_json", data), ("checks_json", checks)):
            if val is not None:
                sets.append(f"{col}=?")
                args.append(json.dumps(val))
        for col, val in (("status", status), ("decision", decision), ("decided_at", decided_at), ("decision_note", note)):
            if val is not None:
                sets.append(f"{col}=?")
                args.append(val)
        if sets:
            with self.conn() as c:
                c.execute(f"UPDATE invoices SET {', '.join(sets)} WHERE id=?", (*args, id))

    def list(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM invoices ORDER BY uploaded_at DESC, rowid DESC").fetchall()
        out = []
        for r in rows:
            d = self._inflate(r)
            data = d["data"]
            out.append({
                "id": d["id"], "filename": d["filename"], "uploaded_at": d["uploaded_at"], "status": d["status"],
                "decision": d["decision"], "vendor_name": data.get("vendor_name"),
                "invoice_number": data.get("invoice_number"), "total": data.get("total"),
                "currency": data.get("currency"),
                "errors": sum(1 for i in d["issues"] if i["severity"] == "error"),
                "warnings": sum(1 for i in d["issues"] if i["severity"] == "warning"),
            })
        return out

    def comparables(self) -> list[dict]:
        """Earlier invoices a new one should be compared against (rejected ones don't count)."""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM invoices WHERE decision != 'rejected'").fetchall()
        return [self._inflate(r) for r in rows]

    def add_event(self, invoice_id, kind, detail=None):
        with self.conn() as c:
            c.execute("INSERT INTO events (invoice_id, ts, kind, detail_json) VALUES (?,?,?,?)",
                      (invoice_id, now(), kind, json.dumps(detail or {})))

    def events(self, invoice_id) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT ts, kind, detail_json FROM events WHERE invoice_id=? ORDER BY id", (invoice_id,)).fetchall()
        return [{"ts": r["ts"], "kind": r["kind"], "detail": json.loads(r["detail_json"] or "{}")} for r in rows]
