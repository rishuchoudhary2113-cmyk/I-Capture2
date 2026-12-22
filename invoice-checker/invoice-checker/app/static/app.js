"use strict";
/* Invoice Checker front end. Plain JS, no build step.
   Every piece of document-derived text goes through esc() before it touches innerHTML. */

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const TEXT_FIELDS = [
  ["vendor_name", "Vendor", "wide"], ["invoice_number", "Invoice number"], ["po_number", "PO number"],
  ["invoice_date", "Invoice date (YYYY-MM-DD)"], ["due_date", "Due date (YYYY-MM-DD)"], ["currency", "Currency"],
  ["vendor_tax_id", "Vendor tax ID"],
];
const NUM_FIELDS = [["subtotal", "Subtotal"], ["discount", "Discount"], ["shipping", "Shipping"], ["tax_rate", "Tax rate %"], ["tax_amount", "Tax"], ["total", "Total"]];
const DOC_TYPES = ["invoice", "credit_note", "statement", "receipt", "purchase_order", "quote", "other"];
const EDIT_KEYS = ["document_type", ...TEXT_FIELDS.map((f) => f[0]), ...NUM_FIELDS.map((f) => f[0]), "line_items"];
const LINE_KEYS = ["description", "quantity", "unit_price", "amount"];

const state = { list: [], tab: "todo", id: null, inv: null, draft: null, ack: false, note: "", busy: false };

// ------------------------------------------------------------------ helpers
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  let body = null;
  try { body = await res.json(); } catch { /* not json */ }
  if (!res.ok) {
    const err = new Error((body && body.error) || `Request failed (${res.status})`);
    err.body = body; err.status = res.status;
    throw err;
  }
  return body;
}
function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (isErr ? " err" : ""); t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), isErr ? 7000 : 3500);
}
const money = (v, cur) => {
  if (typeof v !== "number") return v == null ? "" : String(v);
  try { if (cur && /^[A-Z]{3}$/.test(cur)) return new Intl.NumberFormat(undefined, { style: "currency", currency: cur }).format(v); } catch { /* bad code */ }
  return v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};
const show = (v, isRate) => (typeof v === "number" ? (isRate ? String(v) : v.toFixed(2)) : v == null ? "" : String(v));
const when = (iso) => { try { return new Date(iso).toLocaleString(); } catch { return iso; } };
const clone = (o) => JSON.parse(JSON.stringify(o));
const sig = (d) => JSON.stringify(EDIT_KEYS.map((k) => (k === "line_items"
  ? (d.line_items || []).map((l) => LINE_KEYS.map((x) => String(l[x] ?? "")))
  : String(d[k] ?? ""))));
const isDirty = () => state.inv && sig(state.draft) !== sig(state.inv.data);
const hasError = () => state.inv.issues.some((i) => i.severity === "error");

// ------------------------------------------------------------------- health
async function loadHealth() {
  const h = $("#health");
  try {
    const d = await api("/api/health");
    if (!d.api_key_configured) { h.className = "health bad"; h.textContent = "No ANTHROPIC_API_KEY set: uploads will fail"; }
    else { h.className = "health"; h.textContent = "AI model: " + d.model; }
  } catch { h.className = "health bad"; h.textContent = "Server not reachable"; }
}

// -------------------------------------------------------------------- queue
async function loadList() {
  state.list = (await api("/api/invoices")).invoices;
  renderQueue();
}
function renderQueue() {
  const todo = state.list.filter((i) => i.decision === "pending");
  const done = state.list.filter((i) => i.decision !== "pending");
  $("#count-todo").textContent = todo.length; $("#count-done").textContent = done.length;
  const items = (state.tab === "todo"
    ? [...todo].sort((a, b) => (b.status === "review") - (a.status === "review") || b.errors - a.errors)
    : done);
  const q = $("#queue");
  if (!items.length) { q.innerHTML = `<li class="q-empty">${state.tab === "todo" ? "Nothing waiting. Upload an invoice." : "No decisions yet."}</li>`; return; }
  q.innerHTML = items.map((i) => {
    const pill = i.decision === "pending"
      ? (i.status === "ok" ? `<span class="pill ok">Looks safe</span>` : `<span class="pill ${i.errors ? "error" : "review"}">Needs review</span>`)
      : `<span class="pill ${i.decision}">${i.decision === "approved" ? "Approved" : "Rejected"}</span>`;
    return `<li><button class="q-item ${i.id === state.id ? "sel" : ""}" data-id="${esc(i.id)}">
      <span class="q-top"><span class="q-vendor">${esc(i.vendor_name || i.filename)}</span>${pill}</span>
      <span class="q-sub"><span>${esc(i.invoice_number || "no number")}</span><span>${esc(money(i.total, i.currency))}</span></span>
    </button></li>`;
  }).join("");
}

// ------------------------------------------------------------------- detail
async function select(id) {
  state.id = id; state.ack = false; state.note = "";
  const inv = await api(`/api/invoices/${encodeURIComponent(id)}`);
  setInvoice(inv);
  renderQueue();
}
function setInvoice(inv) {
  state.inv = inv; state.draft = clone(inv.data);
  if (!state.draft.line_items) state.draft.line_items = [];
  renderDetail();
}
function flagClass(field) {
  const s = state.inv.issues.filter((i) => i.field === field).map((i) => i.severity);
  return s.includes("error") ? "flag-error" : s.includes("warning") ? "flag-warning" : "";
}
function fieldHtml(key, label, cls = "", disabled = false) {
  const cur = state.draft[key], was = state.inv.extracted[key];
  const edited = String(cur ?? "") !== String(was ?? "");
  const isRate = key === "tax_rate";
  return `<div class="field ${cls} ${flagClass(key)} ${edited ? "edited" : ""}">
    <label for="f-${key}">${esc(label)}</label>
    <input id="f-${key}" data-f="${key}" value="${esc(show(cur, isRate))}" ${NUM_FIELDS.some((n) => n[0] === key) ? 'inputmode="decimal"' : ""} ${disabled ? "disabled" : ""} autocomplete="off">
    ${edited ? `<span class="was">AI read: ${esc(show(was, isRate) || "nothing")}</span>` : ""}
  </div>`;
}
function linesHtml(disabled) {
  const rows = state.draft.line_items.map((l, i) => `<tr>
    <td><input data-l="${i}" data-k="description" value="${esc(l.description)}" ${disabled ? "disabled" : ""}></td>
    ${["quantity", "unit_price", "amount"].map((k) => `<td class="n"><input data-l="${i}" data-k="${k}" value="${esc(show(l[k], k === "quantity"))}" inputmode="decimal" ${disabled ? "disabled" : ""}></td>`).join("")}
    <td>${disabled ? "" : `<button class="rm" data-rm="${i}" title="Remove line" aria-label="Remove line ${i + 1}">×</button>`}</td></tr>`).join("");
  return `<div id="lines-wrap" class="${flagClass("line_items")} lines-wrap">
    <table class="lines ${flagClass("line_items")}"><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th></th></tr></thead>
    <tbody>${rows || `<tr><td colspan="5" class="hint">No line items were found.</td></tr>`}</tbody></table>
    ${disabled ? "" : `<button class="linebtn" id="add-line">+ Add line</button>`}</div>`;
}
function verdictHtml(inv) {
  const passes = inv.checks.filter((c) => c.outcome === "pass").length;
  const skips = inv.checks.filter((c) => c.outcome === "skip").length;
  const errs = inv.issues.filter((i) => i.severity === "error").length;
  const warns = inv.issues.filter((i) => i.severity === "warning").length;
  if (inv.decision !== "pending") {
    const verb = inv.decision === "approved" ? "Approved" : "Rejected";
    return `<div class="verdict done"><h3>${verb} on ${esc(when(inv.decided_at))}</h3>
      ${inv.decision_note ? `<p class="sub">Note: ${esc(inv.decision_note)}</p>` : ""}</div>`;
  }
  const list = inv.issues.length ? `<ul class="issues">${inv.issues.map((i) => `<li>
      <span class="sev ${esc(i.severity)}">${esc(i.severity)}</span>
      <span>${esc(i.message)}
        ${i.ref ? `<button class="link" data-open="${esc(i.ref)}">Open that invoice</button>` : ""}
        ${i.field ? `<button class="link" data-goto="${esc(i.field)}">Go to field</button>` : ""}</span></li>`).join("")}</ul>` : "";
  if (inv.status === "ok") {
    return `<div class="verdict ok"><h3>Looks safe</h3>
      <p class="sub">${passes} checks passed${skips ? `, ${skips} couldn't run` : ""}. Glance at the document beside the fields before approving. The checks catch common mistakes, not every mistake.</p>${list}</div>`;
  }
  return `<div class="verdict review ${errs ? "has-error" : ""}"><h3>Needs review: ${[errs && `${errs} error${errs > 1 ? "s" : ""}`, warns && `${warns} warning${warns > 1 ? "s" : ""}`].filter(Boolean).join(", ")}</h3>
    <p class="sub">Compare the flagged fields with the document. Fix anything the AI misread, then save to re-run the checks.</p>${list}</div>`;
}
function checksHtml(inv) {
  const mark = { pass: "✓", fail: "✗", skip: "–" };
  return `<details class="card checks"><summary>All ${inv.checks.length} checks</summary><ul class="chk">${inv.checks.map((c) =>
    `<li class="${c.outcome}"><span class="mark">${mark[c.outcome]}</span><span>${esc(c.label)}${c.message ? `<small>${esc(c.message)}</small>` : ""}</span></li>`).join("")}</ul></details>`;
}
function historyHtml(inv) {
  const fmtv = (v) => (Array.isArray(v) ? `${v.length} line(s)` : v == null || v === "" ? "empty" : String(v));
  const rows = inv.events.map((e) => {
    let text = e.kind;
    if (e.kind === "uploaded") text = "Uploaded and read by the AI";
    if (e.kind === "edited") text = "Edited: " + Object.entries(e.detail.changes || {}).map(([k, [a, b]]) => `${k} ${fmtv(a)} → ${fmtv(b)}`).join("; ");
    if (e.kind === "approved") text = "Approved" + (e.detail.note ? `: ${e.detail.note}` : "");
    if (e.kind === "rejected") text = "Rejected" + (e.detail.note ? `: ${e.detail.note}` : "");
    return `<li><b>${esc(when(e.ts))}</b> ${esc(text)}</li>`;
  }).join("");
  return `<div class="card"><h3>History</h3><ul class="history">${rows}</ul></div>`;
}
function actionsHtml(inv) {
  if (inv.decision !== "pending") return "";
  const review = inv.status === "review";
  return `<div class="card actions">
    <h3>Decision</h3>
    <div class="row"><button class="btn primary" id="save">Save changes and re-check</button><span id="dirty-hint" class="hint"></span></div>
    ${review ? `<label class="ack"><input type="checkbox" id="ack" ${state.ack ? "checked" : ""}> <span>I have compared the flagged items with the document.</span></label>` : ""}
    ${review && hasError() ? `<div class="field"><label for="note">This invoice has errors. Why is it OK to approve anyway?</label><textarea id="note" maxlength="1000">${esc(state.note)}</textarea></div>` : ""}
    <div class="row">
      <button class="btn approve ${review ? "caution" : ""}" id="approve">${review ? "Approve anyway" : "Approve for payment"}</button>
      <button class="btn reject" id="reject">Reject</button>
    </div>
    <p class="hint">Approving records your decision here. This tool never pays anything.</p></div>`;
}
function renderDetail() {
  const inv = state.inv, locked = inv.decision !== "pending";
  const preview = inv.mime === "application/pdf"
    ? `<iframe title="Invoice document" src="/api/invoices/${encodeURIComponent(inv.id)}/file#view=FitH"></iframe>`
    : `<img alt="Uploaded invoice" src="/api/invoices/${encodeURIComponent(inv.id)}/file">`;
  $("#detail").innerHTML = `
    <div class="dhead"><h2>${esc(inv.filename)}</h2><small>Uploaded ${esc(when(inv.uploaded_at))}${inv.has_text_layer ? "" : " · scan/photo (no text layer)"}</small></div>
    ${verdictHtml(inv)}
    <div class="cols">
      <div class="preview">${preview}</div>
      <div class="panel">
        <div class="card"><h3>What the AI read (fix anything wrong)</h3>
          <div class="grid">
            <div class="field ${flagClass("document_type")} ${state.draft.document_type !== inv.extracted.document_type ? "edited" : ""}"><label for="f-document_type">Document type</label>
              <select id="f-document_type" data-f="document_type" ${locked ? "disabled" : ""}>${DOC_TYPES.map((t) => `<option value="${t}" ${state.draft.document_type === t ? "selected" : ""}>${t.replace("_", " ")}</option>`).join("")}</select></div>
            ${TEXT_FIELDS.map(([k, l, c]) => fieldHtml(k, l, c, locked)).join("")}
            ${NUM_FIELDS.map(([k, l]) => fieldHtml(k, l, "", locked)).join("")}
          </div></div>
        <div class="card"><h3>Line items</h3>${linesHtml(locked)}</div>
        ${actionsHtml(inv)}
        ${checksHtml(inv)}
        ${inv.data.notes ? `<div class="card"><h3>AI note</h3><p>${esc(inv.data.notes)}</p></div>` : ""}
        ${historyHtml(inv)}
      </div>
    </div>`;
  updateActions();
}
function updateActions() {
  const save = $("#save"); if (!save) return;
  const dirty = isDirty(), review = state.inv.status === "review";
  save.disabled = !dirty || state.busy;
  $("#dirty-hint").textContent = dirty ? "You have unsaved changes." : "";
  const ackOk = !review || state.ack;
  const noteOk = !(review && hasError()) || state.note.trim().length >= 5;
  $("#approve").disabled = dirty || !ackOk || !noteOk || state.busy;
  $("#approve").title = dirty ? "Save your changes first so the checks run on what you typed." : "";
  $("#reject").disabled = state.busy;
}

// ------------------------------------------------------------------ actions
async function save() {
  state.busy = true; updateActions();
  try {
    setInvoice(await api(`/api/invoices/${encodeURIComponent(state.id)}`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ data: state.draft }),
    }));
    toast("Saved. All checks were re-run.");
    await loadList();
  } catch (e) { toast(e.message, true); }
  state.busy = false; updateActions();
}
async function decide(decision) {
  if (decision === "reject" && !confirm("Reject this invoice?")) return;
  state.busy = true; updateActions();
  try {
    setInvoice(await api(`/api/invoices/${encodeURIComponent(state.id)}/decision`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, acknowledged: state.ack, note: state.note }),
    }));
    toast(decision === "approve" ? "Approved." : "Rejected.");
    await loadList();
  } catch (e) {
    toast(e.message, true);
    if (e.body && e.body.invoice) setInvoice(e.body.invoice);   // checks changed since the page loaded
  }
  state.busy = false; updateActions();
}
function goto(field) {
  const el = field === "line_items" ? $("#lines-wrap") : $(`[data-f="${CSS.escape(field)}"]`);
  if (!el) return toast(`Can't find the "${field}" field.`, true);
  el.scrollIntoView({ block: "center", behavior: "smooth" }); if (el.focus) el.focus();
}

// ------------------------------------------------------------------- upload
async function uploadFiles(files) {
  const box = $("#uploading"); box.hidden = false;
  for (const f of files) {
    const row = document.createElement("div"); row.className = "up-row";
    row.innerHTML = `<span class="spinner"></span><span>Reading ${esc(f.name)}… (10–30 s)</span>`;
    box.appendChild(row);
    try {
      const fd = new FormData(); fd.append("file", f);
      const inv = await api("/api/invoices", { method: "POST", body: fd });
      row.remove();
      state.tab = "todo"; $$tabs();
      await loadList(); state.id = inv.id; state.ack = false; state.note = ""; setInvoice(inv); renderQueue();
    } catch (e) {
      row.className = "up-row fail"; row.textContent = `${f.name}: ${e.message}`;
      setTimeout(() => row.remove(), 9000);
    }
  }
  if (!box.children.length) box.hidden = true;
}
function $$tabs() { document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === state.tab)); }

// ------------------------------------------------------------------- wiring
$("#drop").addEventListener("click", () => $("#file").click());
$("#drop").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("#file").click(); } });
$("#file").addEventListener("change", (e) => { uploadFiles([...e.target.files]); e.target.value = ""; });
["dragenter", "dragover"].forEach((n) => $("#drop").addEventListener(n, (e) => { e.preventDefault(); $("#drop").classList.add("over"); }));
["dragleave", "drop"].forEach((n) => $("#drop").addEventListener(n, (e) => { e.preventDefault(); $("#drop").classList.remove("over"); }));
$("#drop").addEventListener("drop", (e) => uploadFiles([...e.dataTransfer.files]));
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => { state.tab = t.dataset.tab; $$tabs(); renderQueue(); }));
$("#queue").addEventListener("click", (e) => { const b = e.target.closest("[data-id]"); if (b) select(b.dataset.id).catch((x) => toast(x.message, true)); });

const detail = $("#detail");
detail.addEventListener("input", (e) => {
  const t = e.target;
  if (t.dataset.f) state.draft[t.dataset.f] = t.value;
  else if (t.dataset.l !== undefined) state.draft.line_items[+t.dataset.l][t.dataset.k] = t.value;
  else if (t.id === "note") state.note = t.value;
  updateActions();
});
detail.addEventListener("change", (e) => { if (e.target.id === "ack") { state.ack = e.target.checked; updateActions(); } });
detail.addEventListener("click", (e) => {
  const t = e.target;
  if (t.id === "save") save();
  else if (t.id === "approve") decide("approve");
  else if (t.id === "reject") decide("reject");
  else if (t.id === "add-line") { state.draft.line_items.push({ description: "", quantity: "", unit_price: "", amount: "" }); renderDetail(); }
  else if (t.dataset.rm !== undefined) { state.draft.line_items.splice(+t.dataset.rm, 1); renderDetail(); }
  else if (t.dataset.goto) goto(t.dataset.goto);
  else if (t.dataset.open) select(t.dataset.open).catch((x) => toast(x.message, true));
});

loadHealth();
loadList().catch((e) => toast(e.message, true));
