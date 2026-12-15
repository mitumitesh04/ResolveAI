"""FastAPI surface for the ResolveAI demo pipeline."""
import asyncio
import hashlib
import json
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app.config import settings
from app.data import VENDORS, po_for, samples
from app.db import connect, initialize_db
from app.extraction import ExtractionError, extract_pdf, extract_purchase_order_pdf, pdf_has_text_layer
from app.pipeline.decide import decide
from app.pipeline.fallback import investigate
from app.pipeline.rules import run_checks
from app.pipeline.validator import validate
from app.schemas import Policy, PurchaseOrderDraft

app = FastAPI(title="ResolveAI", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin, "http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:3001", "http://127.0.0.1:3001"], allow_methods=["*"], allow_headers=["*"])

RUNS: dict[str, dict] = {}
EVENTS: dict[str, list[dict]] = {}
UPLOAD_DIR = Path(__file__).resolve().parents[1] / "uploads"
PO_UPLOAD_DIR = UPLOAD_DIR / "po"
UPLOAD_DIR.mkdir(exist_ok=True)
PO_UPLOAD_DIR.mkdir(exist_ok=True)
initialize_db()


def restore_persisted_runs() -> None:
    """Rehydrate completed runs so history remains available after a restart."""
    with connect() as db:
        rows = db.execute("SELECT * FROM runs WHERE status = 'completed' ORDER BY rowid").fetchall()
        event_rows = db.execute("SELECT * FROM run_events ORDER BY run_id, seq").fetchall()
    for row in rows:
        run = {key: row[key] for key in row.keys() if key not in {
            "extraction_json", "checks_json", "evidence_json", "conclusion_json", "decision_json", "action_json",
        } and row[key] is not None}
        for column, target, default in (
            ("extraction_json", "extraction", {}), ("checks_json", "checks", []),
            ("evidence_json", "evidence", []), ("conclusion_json", "conclusion", None),
            ("decision_json", "decision", None), ("action_json", "action", None),
        ):
            try:
                run[target] = json.loads(row[column]) if row[column] else default
            except (TypeError, json.JSONDecodeError):
                run[target] = default
        if run.get("extraction"):
            run["invoice"] = run["extraction"]
        EVENTS[run["id"]] = []
        RUNS[run["id"]] = run
    for row in event_rows:
        if row["run_id"] not in RUNS:
            continue
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        EVENTS[row["run_id"]].append({"run_id": row["run_id"], "seq": row["seq"], "ts": row["ts"], "stage": row["stage"], "type": row["type"], "payload": payload})


restore_persisted_runs()


def emit(run_id: str, stage: str, event_type: str, payload: dict) -> dict:
    events = EVENTS.setdefault(run_id, [])
    event = {"run_id": run_id, "seq": len(events) + 1, "stage": stage, "type": event_type, "payload": payload}
    events.append(event)
    with connect() as db:
        db.execute("INSERT INTO run_events(run_id,seq,ts,stage,type,payload_json) VALUES (?,?,?,?,?,?)", (run_id, event["seq"], "", stage, event_type, json.dumps(payload)))
        db.commit()
    return event


def vendor_for(invoice):
    if invoice.vendor_gstin:
        with connect() as db:
            row = db.execute("SELECT id,name,gstin,state_code,bank_account_last4,bank_ifsc,approved FROM vendors WHERE gstin = ? COLLATE NOCASE", (invoice.vendor_gstin.strip(),)).fetchone()
        if row:
            return dict(row)
    return next((vendor for vendor in VENDORS if vendor["gstin"].casefold() == (invoice.vendor_gstin or "").strip().casefold()), None)


def configured_policy() -> Policy:
    return Policy(line_price_tolerance_pct=settings.line_price_tolerance_pct, cumulative_overrun_tolerance_pct=settings.cumulative_overrun_tolerance_pct)


def po_for_invoice(invoice):
    reference = (invoice.po_reference or "").strip()
    if not reference:
        return None
    with connect() as db:
        row = db.execute(
            "SELECT po_number, lines_json FROM purchase_orders WHERE po_number = ? COLLATE NOCASE",
            (reference,),
        ).fetchone()
    if row:
        return {"po_number": row["po_number"], "lines": json.loads(row["lines_json"])}
    return next(
        (po_for(sample["id"])
         for sample in samples()
         if po_for(sample["id"])["po_number"].strip().casefold() == reference.casefold()),
        None,
    )


def po_record(po_number: str) -> dict | None:
    with connect() as db:
        row = db.execute("SELECT * FROM purchase_orders WHERE po_number = ? COLLATE NOCASE", (po_number,)).fetchone()
    if not row:
        return None
    record = dict(row)
    record["lines"] = json.loads(record.pop("lines_json") or "[]")
    record["amendments"] = json.loads(record.pop("amendments_json") or "[]")
    if record.get("extraction_json"):
        record["extraction"] = json.loads(record["extraction_json"])
    record.pop("extraction_json", None)
    ledger = ledger_for_po(po_number)
    billed_by_line = {}
    for entry in ledger:
        billed_by_line[entry["line_no"]] = billed_by_line.get(entry["line_no"], 0) + float(entry.get("qty", 0))
    for index, line in enumerate(record["lines"], 1):
        line_no = line.get("line_no", index)
        line["billed_qty"] = billed_by_line.get(line_no, 0)
        line["remaining_qty"] = max(0, float(line.get("qty") or 0) - line["billed_qty"])
    record["ledger"] = ledger
    record["vendor"] = next((vendor for vendor in VENDORS if vendor["id"] == record["vendor_id"]), None)
    if not record["vendor"]:
        with connect() as db:
            vendor_row = db.execute("SELECT id,name,gstin,state_code,bank_account_last4,bank_ifsc,approved FROM vendors WHERE id = ?", (record["vendor_id"],)).fetchone()
        record["vendor"] = dict(vendor_row) if vendor_row else None
    return record


def ledger_for_po(po_number: str) -> list[dict]:
    with connect() as db:
        rows = db.execute("SELECT invoice_id, line_no, qty_billed, amount_billed FROM po_ledger WHERE po_id = ? ORDER BY line_no, id", (po_number,)).fetchall()
    return [{"invoice_number": row["invoice_id"], "line_no": row["line_no"], "qty": row["qty_billed"], "amount": row["amount_billed"]} for row in rows]


def duplicate_history_for(invoice) -> dict | None:
    """Return the best prior-invoice match, with enough detail for evidence."""
    def line_signature(value):
        return sorted((str(line.get("description", "")).strip().casefold(), float(line.get("qty", 0)), float(line.get("unit_price", 0))) for line in value or [])

    with connect() as db:
        rows = db.execute("SELECT id, extraction_json FROM runs WHERE status = 'completed' ORDER BY rowid DESC").fetchall()
    for row in rows:
        try:
            prior = json.loads(row["extraction_json"] or "{}")
        except json.JSONDecodeError:
            continue
        if prior.get("vendor_gstin") != invoice.vendor_gstin:
            continue
        if prior.get("invoice_number") == invoice.invoice_number:
            return {"match_type": "confirmed", "invoice_number": prior.get("invoice_number"), "run_id": row["id"], "reason": "same invoice number and vendor"}
        if prior.get("total") == invoice.total and line_signature(prior.get("lines")) == line_signature([line.model_dump() for line in invoice.lines]):
            return {"match_type": "potential", "invoice_number": prior.get("invoice_number"), "run_id": row["id"], "reason": "same vendor, total and commercial lines"}
    return None


def shaped_run(run_id: str) -> dict:
    run = dict(RUNS[run_id])
    sample = next((item for item in samples() if item["id"] == run.get("sample_id")), None)
    if sample:
        run.setdefault("invoice", sample["invoice"].model_dump(mode="json"))
        run.setdefault("extraction", run["invoice"])
        run.setdefault("po", po_for(sample["id"]))
        run.setdefault("ledger", [{"invoice_number": "KP/26-27/0391", "qty": 20000}, {"invoice_number": "KP/26-27/0402", "qty": 20000}] if sample["id"] == "split_overrun" else [])
    run.setdefault("checks", [])
    run.setdefault("evidence", [])
    run.setdefault("ledger", [])
    run["events"] = EVENTS.get(run_id, [])
    return run


def action_title(decision: dict, conclusion: dict | None) -> str:
    if (conclusion or {}).get("root_cause") == "TAX_INCLUSIVE_PRESENTATION":
        return "Request GST-compliant invoice"
    if decision.get("root_cause") == "BANK_DETAILS_MISMATCH":
        return "Verify vendor bank details before payment"
    return {"APPROVE": "Ready for payment", "REJECT": "Return invoice to vendor"}.get(decision["verdict"], "Review invoice exception")


def action_body(decision: dict, invoice, conclusion: dict | None) -> str:
    root = (conclusion or {}).get("root_cause", "None")
    primary = decision.get("primary_reason") or "No primary exception was identified."
    secondary = decision.get("secondary_reasons") or []
    detail = f" Secondary exceptions: {'; '.join(secondary)}." if secondary else ""
    approval = " Human approval is required before payment." if decision["verdict"] not in ("APPROVE", "APPROVE_WITH_NOTE") else ""
    return f"Invoice {invoice.invoice_number} is {decision['verdict'].replace('_', ' ').lower()}. Primary reason: {primary}. Root cause: {root}.{detail}{approval}"


async def process_invoice(run_id: str, invoice, sample_id: str, extraction_source: str = "demo", filename: str | None = None, ingest_already_emitted: bool = False) -> None:
    sample = next((item for item in samples() if item["id"] == sample_id), None)
    vendor = vendor_for(invoice)
    purchase_order = po_for(sample_id) if sample else po_for_invoice(invoice)
    stored_ledger = ledger_for_po(purchase_order["po_number"]) if purchase_order else []
    duplicate_match = duplicate_history_for(invoice)
    prior = bool(duplicate_match)
    ledger_qty = sum(float(entry.get("qty", 0)) for entry in stored_ledger)
    run = RUNS[run_id]
    if not ingest_already_emitted:
        emit(run_id, "ingest", "stage_started", {})
        await asyncio.sleep(0.02)
        emit(run_id, "ingest", "ingested", {"pages": 1, "has_text_layer": True, "filename": filename, "sha256": hashlib.sha256((filename or sample_id).encode()).hexdigest()})
        emit(run_id, "ingest", "stage_completed", {"duration_ms": 20})
    emit(run_id, "extract", "stage_started", {})
    for group in ("vendor", "invoice", "lines", "tax", "bank"):
        emit(run_id, "extract", "field_extracted", {"group": group, "value": "available"})
    run["extraction_source"] = extraction_source
    run["invoice"] = invoice.model_dump(mode="json")
    run["extraction"] = run["invoice"]
    emit(run_id, "extract", "extracted", {"cached": extraction_source == "cache", "source": extraction_source})
    emit(run_id, "extract", "stage_completed", {"duration_ms": 20})
    emit(run_id, "match", "stage_started", {})
    emit(run_id, "match", "stage_completed", {"vendor": vendor["name"] if vendor else None, "po": purchase_order["po_number"] if purchase_order else None, "po_match_method": "explicit" if purchase_order else "not_found", "duration_ms": 1})
    checks = run_checks(invoice, vendor, purchase_order, ledger_qty, prior, configured_policy(), ledger_lines=stored_ledger, duplicate_match=duplicate_match)
    run["checks"] = [check.model_dump() for check in checks]
    for check in checks:
        emit(run_id, "checks", "check_result", check.model_dump())
    run["evidence"] = [{"evidence_id": "EV-TAX-01", "source": "Invoice tax fields", "data": {"cgst": invoice.cgst, "sgst": invoice.sgst, "igst": invoice.igst, "total_tax": invoice.total_tax, "tax_breakup_present": invoice.tax_breakup_present}}]
    if purchase_order:
        run["evidence"].append({"evidence_id": "EV-01", "source": "PO ledger", "data": {"po_number": purchase_order["po_number"], "lines": stored_ledger, "ordered_lines": purchase_order["lines"]}})
    if duplicate_match:
        run["evidence"].append({"evidence_id": "EV-DUP-01", "source": "Invoice history", "data": duplicate_match})
    if vendor:
        bank_check = next(check for check in checks if check.code == "BANK_DETAILS")
        run["evidence"].append({"evidence_id": "EV-BANK-01", "source": "Vendor master comparison", "data": {"expected": bank_check.expected, "actual": bank_check.actual}})
    if any("EV-PO-01" in check.evidence_refs for check in checks):
        run["evidence"].append({"evidence_id": "EV-PO-01", "source": "PO line mapping", "data": {"po_number": purchase_order["po_number"] if purchase_order else None, "invoice_lines": [line.model_dump() for line in invoice.lines], "po_lines": purchase_order["lines"] if purchase_order else []}})
    if all(check.status == "pass" for check in checks):
        conclusion = None
        emit(run_id, "investigate", "investigation_skipped", {"reason": "All checks passed"})
    elif not purchase_order:
        conclusion = {"root_cause": "PO_MISSING", "confidence": 1.0, "explanation": "No purchase order reference was available, so PO ledger investigation was skipped.", "evidence": [], "recommended_action": "REQUEST_PO", "question_for_reviewer": "Which purchase order should this invoice be matched to?", "validated": True}
        emit(run_id, "investigate", "investigation_skipped", {"reason": "No PO reference; PO ledger investigation skipped."})
    else:
        emit(run_id, "investigate", "stage_started", {})
        conclusion = investigate(checks, invoice, purchase_order, ledger_qty, prior, ledger_lines=stored_ledger, duplicate_match=duplicate_match)
        conclusion["evidence"] = conclusion.get("evidence") or ([{"evidence_id": "EV-01", "field_path": "data.lines", "value": stored_ledger}] if purchase_order else [])
        emit(run_id, "investigate", "agent_step", {"kind": "tool_call", "tool": "get_po_ledger", "purpose": "Check prior billing against the purchase order."})
        prior_by_line = {}
        for item in stored_ledger:
            prior_by_line[item["line_no"]] = prior_by_line.get(item["line_no"], 0) + float(item.get("qty", 0))
        line_summary = "; ".join(f"line {line_no}: {qty:,.0f} prior" for line_no, qty in sorted(prior_by_line.items())) or "no prior line billing"
        emit(run_id, "investigate", "agent_step", {"kind": "tool_result", "tool": "get_po_ledger", "evidence_id": "EV-01", "summary": f"{purchase_order['po_number']}: {line_summary}."})
        emit(run_id, "investigate", "agent_step", {"kind": "conclusion", **conclusion})
        validation = validate(conclusion, run["evidence"])
        conclusion["validated"] = validation["passed"]
        emit(run_id, "investigate", "validation_result", validation)
    decision = decide(invoice.model_dump(), run["checks"], conclusion, configured_policy())
    if conclusion:
        conclusion["root_cause"] = decision["root_cause"]
    action = {"title": action_title(decision, conclusion), "body": action_body(decision, invoice, conclusion)}
    displayed_ledger = stored_ledger
    run.update({"po": purchase_order, "ledger": displayed_ledger, "conclusion": conclusion, "decision": decision, "action": action, "status": "completed", "filename": filename})
    emit(run_id, "decide", "decision", decision)
    emit(run_id, "resolve", "action_generated", action)
    emit(run_id, "resolve", "run_completed", {"verdict": decision["verdict"]})
    with connect() as db:
        db.execute("UPDATE runs SET status=?,stage=?,verdict=?,root_cause=?,extraction_json=?,checks_json=?,evidence_json=?,conclusion_json=?,decision_json=?,action_json=? WHERE id=?", ("completed", "resolve", decision["verdict"], decision["root_cause"], json.dumps(run["extraction"]), json.dumps(run["checks"]), json.dumps(run.get("evidence", [])), json.dumps(conclusion), json.dumps(decision), json.dumps(action), run_id))
        db.commit()


async def fail_upload(run_id: str, message: str, error_payload: dict | None = None) -> None:
    run = RUNS[run_id]
    run.update({"status": "completed", "invoice": {"invoice_number": "Uploaded invoice", "vendor_name": "Extraction unavailable", "total": 0}, "extraction": {}, "checks": [], "evidence": [], "po": None, "ledger": [], "error": message, "error_detail": error_payload, "decision": {"verdict": "HOLD", "deciding_rule": "R5_EXTRACTION_UNAVAILABLE", "root_cause": "EXTRACTION_UNAVAILABLE", "primary_reason": message, "secondary_reasons": [], "reasons": [message], "evidence_refs": []}, "action": {"title": "Retry AI extraction", "body": message}})
    emit(run_id, "extract", "run_failed", {"message": message, "detail": error_payload})
    emit(run_id, "decide", "decision", run["decision"])
    emit(run_id, "resolve", "run_completed", {"verdict": "HOLD"})
    with connect() as db:
        db.execute("UPDATE runs SET status=?,stage=?,verdict=?,decision_json=?,action_json=? WHERE id=?", ("completed", "resolve", "HOLD", json.dumps(run["decision"]), json.dumps(run["action"]), run_id))
        db.commit()


async def process_upload(run_id: str, content: bytes, filename: str, po_reference_override: str | None = None) -> None:
    emit(run_id, "ingest", "stage_started", {"filename": filename})
    emit(run_id, "ingest", "ingested", {"pages": 1, "filename": filename, "has_text_layer": pdf_has_text_layer(content), "sha256": hashlib.sha256(content).hexdigest()})
    emit(run_id, "ingest", "stage_completed", {"duration_ms": 1})
    try:
        invoice, source, _ = await extract_pdf(content, filename)
    except ExtractionError as error:
        await fail_upload(run_id, str(error), error.as_payload())
        return
    if po_reference_override:
        invoice = invoice.model_copy(update={"po_reference": po_reference_override})
    await process_invoice(run_id, invoice, "uploaded", source, filename, ingest_already_emitted=True)


@app.get("/api/health")
def health():
    return {"ok": True, "db": "sqlite", "gemini_configured": bool(settings.gemini_api_key), "groq_configured": bool(settings.groq_api_key), "llm_configured": bool(settings.gemini_api_key or settings.groq_api_key), "agent_mode": settings.agent_mode}


@app.get("/api/samples")
def get_samples():
    return [{"id": item["id"], "label": item["label"], "description": item["description"], "pdf_url": f"/api/samples/{item['id']}/file"} for item in samples()]


@app.get("/api/samples/{sample_id}/file")
def sample_file(sample_id: str):
    if sample_id not in {item["id"] for item in samples()}:
        raise HTTPException(404, "Unknown sample")
    sample = next(item for item in samples() if item["id"] == sample_id)
    path = Path(__file__).resolve().parents[2] / "data" / "invoices" / sample.get("pdf_file", f"{sample_id}.pdf")
    if not path.exists():
        raise HTTPException(404, "Sample PDF is not available in the repository.")
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{path.name}"'})


class PurchaseOrderSave(BaseModel):
    draft: PurchaseOrderDraft
    document_token: str | None = None
    document_hash: str | None = None


def validate_po_draft(draft: PurchaseOrderDraft) -> list[str]:
    errors = []
    if not draft.po_number: errors.append("PO number is required.")
    if not draft.supplier_name: errors.append("Supplier name is required.")
    if not draft.supplier_gstin: errors.append("Supplier GSTIN is required.")
    if not draft.lines: errors.append("At least one PO line is required.")
    for index, line in enumerate(draft.lines, 1):
        if not line.description: errors.append(f"Line {index} description is required.")
        if line.qty is None or line.qty <= 0: errors.append(f"Line {index} quantity must be positive.")
        if line.unit_price is None or line.unit_price < 0: errors.append(f"Line {index} unit price is required.")
    return errors


@app.get("/api/purchase-orders")
def list_purchase_orders(q: str | None = None):
    term = f"%{q.strip()}%" if q and q.strip() else "%"
    with connect() as db:
        rows = db.execute("SELECT po.po_number,po.vendor_id,po.issue_date,po.required_by,po.status,po.currency,po.verification_status,v.name AS vendor_name,v.gstin AS vendor_gstin FROM purchase_orders po LEFT JOIN vendors v ON v.id=po.vendor_id WHERE po.po_number LIKE ? COLLATE NOCASE OR v.name LIKE ? COLLATE NOCASE ORDER BY po.issue_date DESC, po.po_number", (term, term)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/purchase-orders/extract")
async def extract_purchase_order(file: UploadFile = File(...)):
    if file.content_type != "application/pdf":
        raise HTTPException(415, "Only PDF purchase orders are supported")
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, "PDF must be 10 MB or smaller")
    document_hash = hashlib.sha256(content).hexdigest()
    with connect() as db:
        existing = db.execute("SELECT po_number FROM purchase_orders WHERE document_hash = ?", (document_hash,)).fetchone()
    if existing:
        return {"duplicate": True, "existing_po": po_record(existing["po_number"]), "document_hash": document_hash}
    token = str(uuid.uuid4())
    path = PO_UPLOAD_DIR / f"{token}.pdf"
    path.write_bytes(content)
    try:
        draft, source, _ = await extract_purchase_order_pdf(content, file.filename or "purchase-order.pdf")
    except ExtractionError as error:
        raise HTTPException(503, {"message": str(error), "detail": error.as_payload()})
    return {"duplicate": False, "document_token": token, "document_hash": document_hash, "source": source, "draft": draft.model_dump(mode="json"), "validation_errors": validate_po_draft(draft)}


@app.post("/api/purchase-orders")
def save_purchase_order(body: PurchaseOrderSave):
    errors = validate_po_draft(body.draft)
    if errors:
        raise HTTPException(422, {"message": "PO requires verification before saving.", "errors": errors})
    po_number = body.draft.po_number.strip()
    document_hash = body.document_hash
    with connect() as db:
        existing = db.execute("SELECT po_number FROM purchase_orders WHERE po_number = ? COLLATE NOCASE OR (? IS NOT NULL AND document_hash = ?)", (po_number, document_hash, document_hash)).fetchone()
        if existing:
            return {"duplicate": True, "purchase_order": po_record(existing["po_number"])}
        vendor = db.execute("SELECT id FROM vendors WHERE gstin = ? COLLATE NOCASE", (body.draft.supplier_gstin.strip(),)).fetchone()
        vendor_id = vendor["id"] if vendor else f"vendor-{uuid.uuid4()}"
        if not vendor:
            db.execute("INSERT INTO vendors(id,name,gstin,state_code,address,bank_account_last4,bank_ifsc,approved) VALUES (?,?,?,?,?,?,?,?)", (vendor_id, body.draft.supplier_name.strip(), body.draft.supplier_gstin.strip(), (body.draft.supplier_gstin or "")[:2], "", None, None, None))
        source_document = None
        if body.document_token:
            source_path = PO_UPLOAD_DIR / f"{body.document_token}.pdf"
            if source_path.exists(): source_document = str(source_path.relative_to(UPLOAD_DIR.parent.parent)).replace("\\", "/")
        db.execute("INSERT INTO purchase_orders(id,po_number,vendor_id,issue_date,required_by,status,currency,lines_json,amendments_json,source_document,verification_status,extraction_json,document_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (po_number, po_number, vendor_id, body.draft.po_date.isoformat() if body.draft.po_date else None, body.draft.required_by.isoformat() if body.draft.required_by else None, "open", body.draft.currency or "INR", json.dumps([line.model_dump(mode="json") for line in body.draft.lines]), json.dumps([]), source_document, "verified", json.dumps(body.draft.model_dump(mode="json")), document_hash))
        db.commit()
    return {"duplicate": False, "purchase_order": po_record(po_number)}


@app.get("/api/purchase-orders/{po_number}")
def get_purchase_order(po_number: str):
    record = po_record(po_number)
    if not record:
        raise HTTPException(404, "Purchase order not found")
    return record


@app.get("/api/purchase-orders/{po_number}/file")
def get_purchase_order_file(po_number: str):
    record = po_record(po_number)
    if not record or not record.get("source_document"):
        raise HTTPException(404, "Original purchase order document is not available")
    path = Path(__file__).resolve().parents[2] / record["source_document"]
    if not path.exists():
        raise HTTPException(404, "Original purchase order document is not available")
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{path.name}"'})


@app.post("/api/runs")
async def create_run(sample_id: str | None = None, file: UploadFile | None = File(default=None), po_reference: str | None = Form(default=None)):
    if not sample_id and not file:
        raise HTTPException(400, "Provide sample_id or a PDF file")
    run_id = str(uuid.uuid4())
    EVENTS[run_id] = []
    if file:
        if file.content_type != "application/pdf":
            raise HTTPException(415, "Only PDF invoices are supported")
        content = await file.read()
        if len(content) > 10 * 1024 * 1024:
            raise HTTPException(413, "PDF must be 10 MB or smaller")
        if po_reference and not po_record(po_reference):
            raise HTTPException(404, "Selected purchase order was not found")
        path = UPLOAD_DIR / f"{run_id}.pdf"
        path.write_bytes(content)
        RUNS[run_id] = {"id": run_id, "sample_id": "uploaded", "status": "running", "file_path": str(path), "filename": file.filename, "po_reference_override": po_reference}
        with connect() as db:
            db.execute("INSERT INTO runs(id,status,sample_id,agent_mode_used,filename,file_path,po_reference_override) VALUES (?,?,?,?,?,?,?)", (run_id, "running", "uploaded", settings.agent_mode, file.filename, str(path), po_reference))
            db.commit()
        asyncio.create_task(process_upload(run_id, content, file.filename or "invoice.pdf", po_reference))
        return {"run_id": run_id}
    if sample_id not in {item["id"] for item in samples()}:
        raise HTTPException(404, "Unknown sample")
    RUNS[run_id] = {"id": run_id, "sample_id": sample_id, "status": "running"}
    with connect() as db:
        db.execute("INSERT INTO runs(id,status,sample_id,agent_mode_used) VALUES (?,?,?,?)", (run_id, "running", sample_id, settings.agent_mode))
        db.commit()
    sample = next(item for item in samples() if item["id"] == sample_id)
    asyncio.create_task(process_invoice(run_id, sample["invoice"], sample_id))
    return {"run_id": run_id}


@app.get("/api/runs")
def list_runs(verdict: str | None = None):
    return [shaped_run(run_id) for run_id, run in RUNS.items() if not verdict or run.get("decision", {}).get("verdict") == verdict]


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    if run_id not in RUNS:
        raise HTTPException(404, "Run not found")
    return shaped_run(run_id)


@app.get("/api/runs/{run_id}/events")
def get_events(run_id: str):
    return EVENTS.get(run_id, [])


@app.post("/api/runs/{run_id}/retry")
async def retry_run(run_id: str):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    if run.get("sample_id") != "uploaded":
        raise HTTPException(400, "Retry extraction is available for uploaded invoices only")
    if run.get("status") == "running":
        raise HTTPException(409, "Extraction is already running")
    path = Path(run.get("file_path", ""))
    if not path.exists():
        raise HTTPException(404, "The original uploaded PDF is no longer available")
    content = path.read_bytes()
    po_reference_override = run.get("po_reference_override")
    run.clear()
    run.update({"id": run_id, "sample_id": "uploaded", "status": "running", "file_path": str(path), "filename": path.name, "po_reference_override": po_reference_override})
    EVENTS[run_id] = []
    with connect() as db:
        db.execute("DELETE FROM run_events WHERE run_id=?", (run_id,))
        db.execute("UPDATE runs SET status=?,stage=?,verdict=NULL,root_cause=NULL,extraction_json=NULL,checks_json=NULL,evidence_json=NULL,conclusion_json=NULL,decision_json=NULL,action_json=NULL WHERE id=?", ("running", "ingest", run_id))
        db.commit()
    asyncio.create_task(process_upload(run_id, content, path.name, po_reference_override))
    return {"run_id": run_id}


@app.get("/api/runs/{run_id}/stream")
async def stream(run_id: str):
    async def generate():
        sent = 0
        while sent < len(EVENTS.get(run_id, [])) or RUNS.get(run_id, {}).get("status") == "running":
            events = EVENTS.get(run_id, [])
            while sent < len(events):
                yield f"data: {json.dumps(events[sent])}\n\n"
                sent += 1
            await asyncio.sleep(0.05)
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Counterfactual(BaseModel):
    policy_overrides: dict = {}


@app.post("/api/runs/{run_id}/counterfactual")
def counterfactual(run_id: str, body: Counterfactual):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    sample = next((item for item in samples() if item["id"] == run.get("sample_id")), None)
    if not sample:
        raise HTTPException(400, "Counterfactual preview is available for sample runs only")
    policy = Policy(**{**configured_policy().model_dump(), **body.policy_overrides})
    invoice = sample["invoice"]
    preview_po = po_for(sample["id"])
    preview_ledger = ledger_for_po(preview_po["po_number"]) if preview_po else []
    preview_match = {"match_type": "confirmed", "invoice_number": invoice.invoice_number} if sample["id"] == "duplicate_scanned" else None
    checks = run_checks(invoice, vendor_for(invoice), preview_po, policy=policy, ledger_lines=preview_ledger, duplicate_match=preview_match)
    after = decide(invoice.model_dump(), [check.model_dump() for check in checks], run.get("conclusion"), policy)
    return {"before": run.get("decision"), "after": after, "changed_inputs": list(body.policy_overrides)}


@app.get("/api/stats")
def stats():
    verdicts = [run.get("decision", {}).get("verdict") for run in RUNS.values() if run.get("decision")]
    return {"invoices_processed": len(verdicts), "verdict_mix": {verdict: verdicts.count(verdict) for verdict in set(verdicts)}, "exceptions_investigated": sum(1 for run in RUNS.values() if run.get("conclusion"))}


@app.get("/api/runs/{run_id}/file")
def get_file(run_id: str):
    if run_id not in RUNS:
        raise HTTPException(404, "Run not found")
    path = RUNS[run_id].get("file_path")
    if path and Path(path).exists():
        return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{Path(path).name}"'})
    sample_id = RUNS[run_id].get("sample_id")
    sample = next((item for item in samples() if item["id"] == sample_id), None)
    filename = (sample or {}).get("pdf_file", f"{sample_id}.pdf")
    candidate = Path(__file__).resolve().parents[2] / "data" / "invoices" / filename
    if candidate.exists():
        return FileResponse(candidate, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{candidate.name}"'})
    raise HTTPException(404, "Invoice file not found")
