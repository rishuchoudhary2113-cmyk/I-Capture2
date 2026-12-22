import base64
import io

from conftest import codes, upload


def j(resp):
    return resp.get_json()


def test_upload_clean_invoice_is_ok_and_served_back(client, samples):
    r = upload(client, samples, "01_clean_acme_inv1042.pdf")
    inv = j(r)
    assert r.status_code == 201 and inv["status"] == "ok" and inv["decision"] == "pending"
    assert inv["data"]["invoice_number"] == "INV-1042" and inv["has_text_layer"] is True
    f = client.get(f"/api/invoices/{inv['id']}/file")
    assert f.status_code == 200 and f.mimetype == "application/pdf" and f.data.startswith(b"%PDF")
    assert [i["id"] for i in j(client.get("/api/invoices"))["invoices"]] == [inv["id"]]
    assert "doc_text" not in inv


def test_scan_is_accepted_as_an_image(client, samples):
    inv = j(upload(client, samples, "05_scan_skewed_harbour.png"))
    assert inv["mime"] == "image/png" and inv["has_text_layer"] is False and inv["status"] == "ok"


def test_the_original_bug_second_copy_of_an_invoice_is_flagged(client, samples):
    first = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    second = j(upload(client, samples, "02_duplicate_of_01.pdf"))
    assert second["status"] == "review" and "dup_invoice" in codes(second, "error")
    assert [i["ref"] for i in second["issues"] if i["code"] == "dup_invoice"] == [first["id"]]


def test_uploading_the_identical_file_twice_is_flagged(client, samples):
    upload(client, samples, "01_clean_acme_inv1042.pdf")
    again = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    assert {"dup_file", "dup_invoice"} <= codes(again, "error")


def test_rejected_invoices_do_not_count_as_earlier_invoices(client, samples):
    first = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    assert client.post(f"/api/invoices/{first['id']}/decision", json={"decision": "reject"}).status_code == 200
    second = j(upload(client, samples, "02_duplicate_of_01.pdf"))
    assert "dup_invoice" not in codes(second)


# ------------------------------------------------------------------ decisions
def test_safe_invoice_can_be_approved_in_one_step(client, samples):
    inv = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    r = client.post(f"/api/invoices/{inv['id']}/decision", json={"decision": "approve"})
    assert r.status_code == 200 and j(r)["decision"] == "approved"
    assert [e["kind"] for e in j(r)["events"]] == ["uploaded", "approved"]


def test_flagged_invoice_needs_acknowledgement_and_errors_need_a_reason(client, samples):
    upload(client, samples, "01_clean_acme_inv1042.pdf")
    dup = j(upload(client, samples, "02_duplicate_of_01.pdf"))
    url = f"/api/invoices/{dup['id']}/decision"
    assert client.post(url, json={"decision": "approve"}).status_code == 409
    assert client.post(url, json={"decision": "approve", "acknowledged": True}).status_code == 409
    assert client.post(url, json={"decision": "approve", "acknowledged": True, "note": "ok"}).status_code == 409
    r = client.post(url, json={"decision": "approve", "acknowledged": True, "note": "Supplier confirmed first one was void"})
    assert r.status_code == 200 and j(r)["decision"] == "approved" and j(r)["decision_note"].startswith("Supplier")
    assert j(r)["events"][-1]["detail"]["issues_at_decision"]       # what was flagged is on the record


def test_warning_only_invoice_needs_acknowledgement_but_not_a_note(client, samples):
    upload(client, samples, "01_clean_acme_inv1042.pdf")
    sim = j(upload(client, samples, "10_same_amount_new_number.pdf"))
    assert codes(sim, "error") == set() and "dup_invoice" in codes(sim, "warning")
    url = f"/api/invoices/{sim['id']}/decision"
    assert client.post(url, json={"decision": "approve"}).status_code == 409
    assert client.post(url, json={"decision": "approve", "acknowledged": True}).status_code == 200


def test_decision_recomputes_checks_so_a_later_duplicate_is_not_missed(client, samples):
    a = j(upload(client, samples, "02_duplicate_of_01.pdf"))        # uploaded first, so looks fine
    assert a["status"] == "ok"
    b = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))     # now the pair exists; b is flagged
    assert b["status"] == "review"
    r = client.post(f"/api/invoices/{a['id']}/decision", json={"decision": "approve"})
    assert r.status_code == 409 and j(r)["invoice"]["status"] == "review"


def test_decided_invoice_is_locked(client, samples):
    inv = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    client.post(f"/api/invoices/{inv['id']}/decision", json={"decision": "approve"})
    assert client.post(f"/api/invoices/{inv['id']}/decision", json={"decision": "reject"}).status_code == 409
    assert client.put(f"/api/invoices/{inv['id']}", json={"data": {"total": 1}}).status_code == 409


def test_bad_decision_value(client, samples):
    inv = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    assert client.post(f"/api/invoices/{inv['id']}/decision", json={"decision": "maybe"}).status_code == 400


# --------------------------------------------------------------------- edits
def test_clerk_can_fix_an_ai_misread_and_checks_rerun(client, samples):
    client.ai.overrides["01_clean_acme_inv1042.pdf"] = {"total": 154.24,
        "uncertain_fields": [{"field": "total", "reason": "smudged"}]}
    inv = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    assert inv["status"] == "review" and {"total_math", "text_total", "ai_unsure"} <= codes(inv)
    fixed = j(client.put(f"/api/invoices/{inv['id']}", json={"data": {"total": "145.24"}}))
    assert fixed["status"] == "ok" and fixed["data"]["total"] == 145.24
    assert fixed["data"]["uncertain_fields"] == []                     # the clerk looked at it
    assert fixed["extracted"]["total"] == 154.24                       # what the AI said is preserved
    assert fixed["events"][-1]["kind"] == "edited" and fixed["events"][-1]["detail"]["changes"]["total"] == [154.24, 145.24]


def test_editing_cannot_launder_a_total_that_is_not_in_the_document(client, samples):
    inv = j(upload(client, samples, "03_wrong_total_brightline.pdf"))           # supplier printed 1,475.00, maths says 1,375.00
    assert "total_math" in codes(inv, "error")
    edited = j(client.put(f"/api/invoices/{inv['id']}", json={"data": {"total": "1375.00"}}))
    assert "total_math" not in codes(edited) and "text_total" in codes(edited, "error") and edited["status"] == "review"


def test_edit_validates_input_and_ignores_ai_only_fields(client, samples):
    client.ai.overrides["09_reminder_stamp_northwind.pdf"] = {}
    inv = j(upload(client, samples, "09_reminder_stamp_northwind.pdf"))
    r = j(client.put(f"/api/invoices/{inv['id']}", json={"data": {"marked_as": [], "total": "abc"}}))
    assert r["data"]["marked_as"] == ["REMINDER"] and "numeric" in codes(r, "error")
    assert client.put(f"/api/invoices/{inv['id']}", json={"nope": 1}).status_code == 400


def test_clerk_can_edit_line_items(client, samples):
    inv = j(upload(client, samples, "01_clean_acme_inv1042.pdf"))
    lines = inv["data"]["line_items"]
    lines[0]["amount"] = "30.00"
    r = j(client.put(f"/api/invoices/{inv['id']}", json={"data": {"line_items": lines}}))
    assert {"line_math", "lines_sum"} <= codes(r)


# ----------------------------------------------------------- bad input / errors
def test_rejects_missing_empty_and_unsupported_files(client):
    assert client.post("/api/invoices", data={}, content_type="multipart/form-data").status_code == 400
    assert client.post("/api/invoices", data={"file": (io.BytesIO(b""), "a.pdf")}, content_type="multipart/form-data").status_code == 400
    r = client.post("/api/invoices", data={"file": (io.BytesIO(b"MZ\x90 exe"), "evil.pdf")}, content_type="multipart/form-data")
    assert r.status_code == 415 and "PDF" in j(r)["error"]


def test_corrupt_pdf_gets_a_friendly_error(client):
    r = client.post("/api/invoices", data={"file": (io.BytesIO(b"%PDF-1.4 this is not really a pdf"), "x.pdf")}, content_type="multipart/form-data")
    assert r.status_code == 422 and "corrupt" in j(r)["error"].lower()


def test_ai_failure_is_reported_and_nothing_is_stored(tmp_path, samples):
    from app.extract import ExtractionError
    from app.main import create_app

    def boom(*_):
        raise ExtractionError("The AI service is busy right now.", 429)

    c = create_app({"DATA_DIR": tmp_path, "EXTRACTOR": boom}).test_client()
    r = upload(c, samples, "01_clean_acme_inv1042.pdf")
    assert r.status_code == 429 and "busy" in j(r)["error"]
    assert j(c.get("/api/invoices"))["invoices"] == []


def test_oversized_upload(tmp_path, fake_ai, samples):
    from app.main import create_app
    c = create_app({"DATA_DIR": tmp_path, "EXTRACTOR": fake_ai, "MAX_CONTENT_LENGTH": 1000}).test_client()
    assert upload(c, samples, "05_scan_skewed_harbour.png").status_code == 413


def test_unknown_invoice_404(client):
    assert client.get("/api/invoices/nope").status_code == 404
    assert client.get("/api/invoices/nope/file").status_code == 404


def test_big_phone_photo_is_shrunk_before_it_goes_to_the_ai(tmp_path, fake_ai):
    from PIL import Image
    from app.main import create_app
    seen = {}

    def spy(data, mime):
        seen["mime"], seen["size"] = mime, Image.open(io.BytesIO(data)).size
        return {"document_type": "other"}

    buf = io.BytesIO()
    Image.new("RGB", (4000, 3000), "white").save(buf, "PNG")
    c = create_app({"DATA_DIR": tmp_path, "EXTRACTOR": spy}).test_client()
    r = c.post("/api/invoices", data={"file": (io.BytesIO(buf.getvalue()), "photo.png")}, content_type="multipart/form-data")
    assert r.status_code == 201 and seen["mime"] == "image/jpeg" and max(seen["size"]) <= 2400


# ------------------------------------------------------------------ plumbing
def test_password_protection(tmp_path, fake_ai):
    from app.main import create_app
    c = create_app({"DATA_DIR": tmp_path, "EXTRACTOR": fake_ai, "APP_PASSWORD": "s3cret"}).test_client()
    assert c.get("/api/health").status_code == 200                       # health stays open for the host's checks
    assert c.get("/api/invoices").status_code == 401 and c.get("/").status_code == 401
    good = {"Authorization": "Basic " + base64.b64encode(b"clerk:s3cret").decode()}
    bad = {"Authorization": "Basic " + base64.b64encode(b"clerk:wrong").decode()}
    assert c.get("/api/invoices", headers=good).status_code == 200
    assert c.get("/api/invoices", headers=bad).status_code == 401


def test_index_and_static_are_served(client):
    assert b"Invoice Checker" in client.get("/").data
    assert client.get("/static/app.js").status_code == 200 and client.get("/static/style.css").status_code == 200
    assert client.get("/static/../main.py").status_code == 404


def test_missing_api_key_gives_a_clear_error(tmp_path, samples, monkeypatch):
    from app.main import create_app
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = create_app({"DATA_DIR": tmp_path}).test_client()          # real extractor, no key
    r = upload(c, samples, "01_clean_acme_inv1042.pdf")
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in j(r)["error"]
    assert j(c.get("/api/health"))["api_key_configured"] is False
