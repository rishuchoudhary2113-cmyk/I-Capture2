"""Flask app: upload -> read with AI -> check with code -> clerk reviews -> approve / reject."""
from __future__ import annotations

import hashlib
import hmac
import io
import logging
import os
import uuid
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory
from PIL import Image, ImageOps, UnidentifiedImageError

from . import extract as extractor_mod
from .normalize import DATE_FIELDS, NUMBER_FIELDS, TEXT_FIELDS, normalize_data
from .store import Store, now
from .textcheck import PdfProblem, extract_pdf_text
from .validate import validate

log = logging.getLogger("invoice-checker")
BASE = Path(__file__).resolve().parent.parent
MAX_UPLOAD_MB = 10
EXT = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
# What a clerk may correct. AI observations (stamps, "unsure" flags, multi-invoice) are not editable.
EDITABLE = set(TEXT_FIELDS) - {"notes"} | set(DATE_FIELDS) | set(NUMBER_FIELDS) | {"currency", "line_items", "document_type"}


def sniff_mime(b: bytes) -> str | None:
    if b.startswith(b"%PDF"):
        return "application/pdf"
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return None


def prepare_image(b: bytes, mime: str) -> tuple[bytes, str]:
    """Upright phone photos and shrink huge images so the AI service accepts them."""
    try:
        img = Image.open(io.BytesIO(b))
        img.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("That image could not be opened.") from exc
    rotated = img.getexif().get(0x0112, 1) not in (1, None)
    img = ImageOps.exif_transpose(img)
    too_big = max(img.size) > 2400 or len(b) > 4_000_000
    if not rotated and not too_big:
        return b, mime
    if max(img.size) > 2400:
        img.thumbnail((2400, 2400))
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue(), "image/jpeg"


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.update(
        DATA_DIR=Path(os.environ.get("DATA_DIR", BASE / "data")),
        APP_PASSWORD=os.environ.get("APP_PASSWORD") or None,
        EXTRACTOR=extractor_mod.extract_invoice,
        MAX_CONTENT_LENGTH=MAX_UPLOAD_MB * 1024 * 1024,
    )
    app.config.update(config or {})
    data_dir: Path = Path(app.config["DATA_DIR"])
    (data_dir / "uploads").mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "invoices.db")
    static = Path(__file__).parent / "static"

    # ------------------------------------------------------------- plumbing
    @app.before_request
    def require_password():
        pw = app.config["APP_PASSWORD"]
        if not pw or request.path == "/api/health":
            return None
        auth = request.authorization
        if auth and auth.password and hmac.compare_digest(auth.password.encode(), pw.encode()):
            return None
        return ("Password required", 401, {"WWW-Authenticate": 'Basic realm="Invoice Checker"'})

    @app.after_request
    def headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(413)
    def too_large(_):
        return jsonify(error=f"File is too large (limit {MAX_UPLOAD_MB} MB)."), 413

    @app.errorhandler(404)
    def not_found(_):
        return jsonify(error="Not found."), 404

    @app.errorhandler(Exception)
    def crash(exc):
        from werkzeug.exceptions import HTTPException
        if isinstance(exc, HTTPException):
            return jsonify(error=exc.description), exc.code
        log.exception("Unhandled error")
        return jsonify(error="Something went wrong on the server."), 500

    def full(inv: dict) -> dict:
        """What the UI gets for one invoice (no raw document text)."""
        out = {k: v for k, v in inv.items() if k != "doc_text"}
        out["has_text_layer"] = bool((inv.get("doc_text") or "").strip())
        out["events"] = store.events(inv["id"])
        return out

    def recheck(inv_id: str, data: dict, inv: dict) -> dict:
        known = [k for k in store.comparables() if k["id"] != inv_id]
        return validate(data, doc_text=inv.get("doc_text"), known=known, self_id=inv_id, file_hash=inv["file_hash"])

    # ---------------------------------------------------------------- pages
    @app.get("/")
    def index():
        return send_from_directory(static, "index.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return send_from_directory(static, name)

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, model=extractor_mod.model_name(),
                       api_key_configured=bool(os.environ.get("ANTHROPIC_API_KEY")),
                       password_protected=bool(app.config["APP_PASSWORD"]))

    # ------------------------------------------------------------- invoices
    @app.post("/api/invoices")
    def upload():
        f = request.files.get("file")
        if f is None:
            return jsonify(error="No file was uploaded."), 400
        raw = f.read()
        if not raw:
            return jsonify(error="The file is empty."), 400
        mime = sniff_mime(raw)
        if mime is None:
            return jsonify(error="Unsupported file. Upload a PDF, PNG, JPG or WEBP."), 415
        file_hash = hashlib.sha256(raw).hexdigest()
        text = None
        try:
            if mime == "application/pdf":
                stored, text = raw, extract_pdf_text(raw)
            else:
                stored, mime = prepare_image(raw, mime)
        except (PdfProblem, ValueError) as exc:
            return jsonify(error=str(exc)), 422

        try:
            raw_result = app.config["EXTRACTOR"](stored, mime)
        except extractor_mod.ExtractionError as exc:
            return jsonify(error=str(exc)), exc.status

        extracted = normalize_data(raw_result)
        inv_id = uuid.uuid4().hex[:12]
        known = store.comparables()
        result = validate(extracted, doc_text=text, known=known, self_id=inv_id, file_hash=file_hash)
        (data_dir / "uploads" / f"{inv_id}.{EXT[mime]}").write_bytes(stored)
        name = (f.filename or "invoice")[:200]
        store.create(id=inv_id, filename=name, mime=mime, file_hash=file_hash, doc_text=text,
                     extracted=extracted, data=extracted, checks=result["checks"], status=result["status"])
        return jsonify(full(store.get(inv_id))), 201

    @app.get("/api/invoices")
    def list_invoices():
        return jsonify(invoices=store.list())

    @app.get("/api/invoices/<inv_id>")
    def get_invoice(inv_id):
        inv = store.get(inv_id)
        if not inv:
            return jsonify(error="Invoice not found."), 404
        return jsonify(full(inv))

    @app.get("/api/invoices/<inv_id>/file")
    def get_file(inv_id):
        inv = store.get(inv_id)
        if not inv:
            return jsonify(error="Invoice not found."), 404
        path = data_dir / "uploads" / f"{inv['id']}.{EXT[inv['mime']]}"
        return send_file(path, mimetype=inv["mime"], conditional=True)

    @app.put("/api/invoices/<inv_id>")
    def edit_invoice(inv_id):
        inv = store.get(inv_id)
        if not inv:
            return jsonify(error="Invoice not found."), 404
        if inv["decision"] != "pending":
            return jsonify(error=f"This invoice was already {inv['decision']}. It can't be edited."), 409
        payload = (request.get_json(silent=True) or {}).get("data")
        if not isinstance(payload, dict):
            return jsonify(error="Expected {\"data\": {...}}."), 400

        old = inv["data"]
        new = normalize_data({**old, **{k: v for k, v in payload.items() if k in EDITABLE}})
        # keep AI observations the clerk can't edit
        for k in ("contains_multiple_invoices", "marked_as", "notes", "uncertain_fields"):
            new[k] = old.get(k, new[k])
        changes = {k: [old.get(k), new.get(k)] for k in EDITABLE if old.get(k) != new.get(k)}
        # a clerk who retyped a field the AI was unsure about has looked at it
        new["uncertain_fields"] = [u for u in new["uncertain_fields"] if u["field"] not in changes]

        result = recheck(inv_id, new, inv)
        store.update(inv_id, data=new, checks=result["checks"], status=result["status"])
        if changes:
            store.add_event(inv_id, "edited", {"changes": changes})
        return jsonify(full(store.get(inv_id)))

    @app.post("/api/invoices/<inv_id>/decision")
    def decide(inv_id):
        inv = store.get(inv_id)
        if not inv:
            return jsonify(error="Invoice not found."), 404
        if inv["decision"] != "pending":
            return jsonify(error=f"This invoice was already {inv['decision']}."), 409
        body = request.get_json(silent=True) or {}
        decision, note = body.get("decision"), (body.get("note") or "").strip()[:1000]
        if decision not in ("approve", "reject"):
            return jsonify(error="decision must be 'approve' or 'reject'."), 400

        # Re-run every check at decision time: another upload may have made this a duplicate since.
        result = recheck(inv_id, inv["data"], inv)
        store.update(inv_id, checks=result["checks"], status=result["status"])
        issues = [c for c in result["checks"] if c["outcome"] == "fail"]
        has_error = any(i["severity"] == "error" for i in issues)

        if decision == "approve" and result["status"] == "review":
            if not body.get("acknowledged"):
                return jsonify(error="Confirm you have checked the flagged items before approving.",
                               invoice=full(store.get(inv_id))), 409
            if has_error and len(note) < 5:
                return jsonify(error="This invoice has errors. Write a short reason for approving it anyway.",
                               invoice=full(store.get(inv_id))), 409

        stamp = now()
        store.update(inv_id, decision="approved" if decision == "approve" else "rejected", decided_at=stamp, note=note or None)
        store.add_event(inv_id, "approved" if decision == "approve" else "rejected",
                        {"note": note, "issues_at_decision": [i["code"] for i in issues]})
        return jsonify(full(store.get(inv_id)))

    return app
