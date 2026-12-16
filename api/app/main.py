"""FastAPI surface for the ResolveAI demo pipeline."""
import asyncio
import hashlib
import json
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app.config import settings
from app.data import po_for, samples
from app.db import connect, initialize_db
from app.extraction import ExtractionError, extract_pdf, extract_purchase_order_pdf, pdf_has_text_layer
from app.pipeline.decide import decide
from app.pipeline.investigation import investigate_exceptions
from app.pipeline.rules import invoice_arithmetic, run_checks
from app.schemas import Policy, PurchaseOrderDraft, VendorUpsert

app = FastAPI(title="ResolveAI", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin, "http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:3001", "http://127.0.0.1:3001"], allow_methods=["*"], allow_headers=["*"])

RUNS: dict[str, dict] = {}
EVENTS: dict[str, list[dict]] = {}
UPLOAD_DIR = Path(__file__).resolve().parents[1] / "uploads"
PO_UPLOAD_DIR = UPLOAD_DIR / "po"
UPLOAD_DIR.mkdir(exist_ok=True)
PO_UPLOAD_DIR.mkdir(exist_ok=True)
initialize_db()


def normalize_identifier(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _account_digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _safe_invoice_data(payload: dict) -> dict:
    safe = dict(payload)
    account = safe.pop("bank_account_number", None)
    if account and not safe.get("bank_account_last4"):
        digits = _account_digits(account)
        safe["bank_account_last4"] = digits[-4:] if len(digits) >= 4 else None
    return safe


def _public_vendor(vendor: dict | None) -> dict | None:
    if not vendor:
        return None
    account = vendor.get("bank_account_number") or vendor.get("bank_account_last4")
    digits = _account_digits(account)
    approved = vendor.get("approved")
    return {
        "id": vendor.get("id"),
        "name": vendor.get("name"),
        "gstin": vendor.get("gstin"),
        "state_code": vendor.get("state_code"),
        "address": vendor.get("address"),
        "bank_account_last4": digits[-4:] if len(digits) >= 4 else None,
        "bank_account_present": bool(str(account or "").strip()),
        "bank_ifsc": vendor.get("bank_ifsc"),
        "approved": None if approved is None else bool(approved),
    }


def _canonical_gstin(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", value).upper()


def _vendor_for_gstin(db, gstin: str, exclude_id: str | None = None):
    key = normalize_identifier(gstin)
    rows = db.execute("SELECT id,gstin FROM vendors ORDER BY rowid DESC").fetchall()
    return next(
        (row for row in rows if row["id"] != exclude_id and normalize_identifier(row["gstin"]) == key),
        None,
    )


def _validate_vendor_identity(name: str, gstin: str | None) -> tuple[str, str]:
    cleaned_name = name.strip()
    canonical_gstin = _canonical_gstin(gstin.strip()) if gstin else ""
    if not cleaned_name:
        raise HTTPException(422, "Vendor name is required")
    if not canonical_gstin:
        raise HTTPException(422, "Supplier GSTIN is required to create or match a vendor record")
    return cleaned_name, canonical_gstin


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
    target_gstin = normalize_identifier(invoice.vendor_gstin)
    if target_gstin:
        with connect() as db:
            rows = db.execute("SELECT * FROM vendors ORDER BY rowid DESC").fetchall()
            row = next((item for item in rows if normalize_identifier(item["gstin"]) == target_gstin), None)
        if row:
            result = dict(row)
            if result.get("approved") is not None:
                result["approved"] = bool(result["approved"])
            return result
    return None


def configured_policy() -> Policy:
    return Policy(line_price_tolerance_pct=settings.line_price_tolerance_pct, cumulative_overrun_tolerance_pct=settings.cumulative_overrun_tolerance_pct)


def po_for_invoice(invoice):
    reference = (invoice.po_reference or "").strip()
    if not reference:
        return None
    record = po_record(reference)
    if record:
        return record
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
    with connect() as db:
        vendor_row = db.execute("SELECT * FROM vendors WHERE id = ?", (record["vendor_id"],)).fetchone()
    record["vendor"] = _public_vendor(dict(vendor_row) if vendor_row else None)
    return record


def ledger_for_po(po_number: str) -> list[dict]:
    with connect() as db:
        rows = db.execute("SELECT invoice_id, line_no, qty_billed, amount_billed FROM po_ledger WHERE po_id = ? ORDER BY line_no, id", (po_number,)).fetchall()
    return [{"invoice_number": row["invoice_id"], "line_no": row["line_no"], "qty": row["qty_billed"], "amount": row["amount_billed"]} for row in rows]


def duplicate_history_for(invoice, vendor_gstin=None, invoice_number=None) -> dict | None:
    """Return the best prior-invoice match, with enough detail for evidence."""
    def line_signature(value):
        return sorted((str(line.get("description", "")).strip().casefold(), float(line.get("qty") or 0), float(line.get("unit_price") or 0)) for line in value or [])

    target_gstin = normalize_identifier(vendor_gstin if vendor_gstin is not None else invoice.vendor_gstin)
    target_number = normalize_identifier(invoice_number if invoice_number is not None else invoice.invoice_number)
    if not target_gstin or not target_number:
        return None
    potential_match = None
    different_vendor_match = None
    with connect() as db:
        rows = db.execute("SELECT id, extraction_json FROM runs WHERE status = 'completed' ORDER BY rowid DESC").fetchall()
    for row in rows:
        try:
            prior = json.loads(row["extraction_json"] or "{}")
        except json.JSONDecodeError:
            continue
        prior_gstin = normalize_identifier(prior.get("vendor_gstin"))
        prior_number = normalize_identifier(prior.get("invoice_number"))
        same_vendor = prior_gstin == target_gstin
        same_number = prior_number == target_number
        if same_vendor and same_number:
            return {"match_type": "confirmed", "invoice_number": prior.get("invoice_number"), "run_id": row["id"], "reason": "same invoice number and vendor"}
        if same_vendor and prior.get("total") == invoice.total and line_signature(prior.get("lines")) == line_signature([line.model_dump() for line in invoice.lines]):
            potential_match = potential_match or {"match_type": "potential", "invoice_number": prior.get("invoice_number"), "run_id": row["id"], "reason": "same vendor, total and commercial lines"}
        elif same_number and prior_gstin and prior_gstin != target_gstin:
            different_vendor_match = different_vendor_match or {"match_type": "different_vendor", "invoice_number": prior.get("invoice_number"), "run_id": row["id"], "reason": "same invoice number, different vendor"}
    return potential_match or different_vendor_match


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
    for key in ("invoice", "extraction"):
        if isinstance(run.get(key), dict):
            run[key] = _safe_invoice_data(run[key])
    run["events"] = EVENTS.get(run_id, [])
    return run


def action_title(decision: dict, conclusion: dict | None, checks: list[dict] | None = None) -> str:
    if (conclusion or {}).get("root_cause") == "TAX_INCLUSIVE_PRESENTATION":
        return "Request GST-compliant invoice"
    if decision.get("root_cause") == "BANK_DETAILS_MISMATCH":
        return "Verify vendor bank details before payment"
    checks_by_code = {check.get("code"): check for check in checks or []}
    if decision.get("deciding_rule") == "R2_EXACT_DUPLICATE":
        return "Verify the previous invoice before payment"
    if decision.get("deciding_rule") == "R15_NEEDS_REVIEW":
        if checks_by_code.get("DUPLICATE_CHECK", {}).get("status") == "needs_review":
            return "Verify the previous invoice before payment"
        approval_missing = checks_by_code.get("VENDOR_APPROVED", {}).get("status") == "needs_review"
        bank_incomplete = checks_by_code.get("BANK_DETAILS", {}).get("status") == "needs_review"
        if approval_missing and bank_incomplete:
            return "Request approval from the procurement team and complete vendor banking verification"
        if approval_missing:
            return "Request approval from the procurement team"
        if bank_incomplete:
            return "Complete vendor banking verification"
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
    stored_ledger = purchase_order.get("ledger") if purchase_order and "ledger" in purchase_order else (ledger_for_po(purchase_order["po_number"]) if purchase_order else [])
    duplicate_match = duplicate_history_for(invoice)
    prior = bool(duplicate_match)
    ledger_qty = sum(float(entry.get("qty", 0)) for entry in stored_ledger)
    arithmetic = invoice_arithmetic(invoice)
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
    run["invoice"] = _safe_invoice_data(invoice.model_dump(mode="json"))
    run["extraction"] = run["invoice"]
    emit(run_id, "extract", "extracted", {"cached": extraction_source == "cache", "source": extraction_source})
    emit(run_id, "extract", "stage_completed", {"duration_ms": 20})
    emit(run_id, "match", "stage_started", {})
    emit(run_id, "match", "stage_completed", {"vendor": vendor["name"] if vendor else None, "po": purchase_order["po_number"] if purchase_order else None, "po_match_method": "explicit" if purchase_order else "not_found", "duration_ms": 1})
    checks = run_checks(invoice, vendor, purchase_order, ledger_qty, prior, configured_policy(), ledger_lines=stored_ledger, duplicate_match=duplicate_match, arithmetic_result=arithmetic)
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
    if not any(check.status in ("fail", "needs_review") for check in checks):
        conclusion = None
        emit(run_id, "investigate", "investigation_skipped", {"reason": "No failed or review-required checks"})
    else:
        emit(run_id, "investigate", "stage_started", {})
        def find_po(arguments):
            reference = normalize_identifier(arguments.get("po_number"))
            if not reference:
                return {"queried": False, "found": False, "reason": "The invoice has no PO reference."}
            record = None
            if purchase_order and normalize_identifier(purchase_order.get("po_number")) == reference:
                record = {**purchase_order, "ledger": stored_ledger}
            return {"queried": True, "found": bool(record), "record": record}

        def find_vendor(arguments):
            requested_gstin = normalize_identifier(arguments.get("vendor_gstin"))
            invoice_gstin = normalize_identifier(invoice.vendor_gstin)
            if not requested_gstin or not invoice_gstin:
                return {"queried": False, "found": False, "vendor": None, "reason": "The invoice GSTIN is unavailable."}
            if normalize_identifier(requested_gstin) != normalize_identifier(invoice_gstin):
                return {"queried": False, "found": False, "reason": "Vendor lookup is restricted to the invoice GSTIN."}
            return {"queried": True, "found": bool(vendor), "vendor": _public_vendor(vendor)}

        def find_history(arguments):
            requested_gstin = normalize_identifier(arguments.get("vendor_gstin"))
            requested_number = normalize_identifier(arguments.get("invoice_number"))
            if not requested_gstin or not requested_number:
                return {"queried": False, "found": False, "matches": [], "reason": "Invoice number or vendor GSTIN is unavailable."}
            if requested_gstin != normalize_identifier(invoice.vendor_gstin) or requested_number != normalize_identifier(invoice.invoice_number):
                return {"queried": False, "found": False, "matches": [], "reason": "History lookup is restricted to the current invoice and vendor."}
            return {"queried": True, "found": bool(duplicate_match), "matches": [duplicate_match] if duplicate_match else [], "scope": "completed invoice history in the shared local database"}

        investigation_tools = {
            "get_po_record": {"source": "Purchase-order master and billing ledger", "handler": find_po, "reused": True},
            "get_vendor_master": {"source": "Vendor master", "handler": find_vendor, "reused": True},
            "search_invoice_history": {"source": "Completed invoice history", "handler": find_history, "reused": True},
            "calculate_invoice_arithmetic": {"source": "Extracted invoice line and tax fields", "handler": lambda _arguments: arithmetic, "reused": True},
        }
        result = investigate_exceptions(
            checks,
            invoice,
            investigation_tools,
            lambda event_type, payload: emit(run_id, "investigate", event_type, payload),
        )
        run["evidence"].extend(result["evidence"])
        conclusion = result["conclusion"]
        run["investigation_status"] = result["status"]
        if result.get("provider"):
            run["agent_mode_used"] = result["provider"]
    decision = decide(invoice.model_dump(), run["checks"], conclusion, configured_policy())
    if conclusion:
        conclusion["root_cause"] = decision["root_cause"]
    action = {"title": action_title(decision, conclusion, run["checks"]), "body": action_body(decision, invoice, conclusion)}
    displayed_ledger = stored_ledger
    run.update({"po": purchase_order, "ledger": displayed_ledger, "conclusion": conclusion, "decision": decision, "action": action, "status": "completed", "filename": filename})
    emit(run_id, "decide", "decision", decision)
    emit(run_id, "resolve", "action_generated", action)
    emit(run_id, "resolve", "run_completed", {"verdict": decision["verdict"]})
    with connect() as db:
        db.execute("UPDATE runs SET status=?,stage=?,verdict=?,root_cause=?,agent_mode_used=?,extraction_json=?,checks_json=?,evidence_json=?,conclusion_json=?,decision_json=?,action_json=? WHERE id=?", ("completed", "resolve", decision["verdict"], decision["root_cause"], run.get("agent_mode_used", settings.agent_mode), json.dumps(run["extraction"]), json.dumps(run["checks"]), json.dumps(run.get("evidence", [])), json.dumps(conclusion), json.dumps(decision), json.dumps(action), run_id))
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


@app.get("/api/vendors")
def list_vendors(q: str | None = None):
    with connect() as db:
        rows = db.execute("SELECT * FROM vendors ORDER BY name COLLATE NOCASE").fetchall()
    term = normalize_identifier(q)
    if term:
        rows = [
            row for row in rows
            if term in normalize_identifier(row["name"]) or term in normalize_identifier(row["gstin"])
        ]
    return [_public_vendor(dict(row)) for row in rows]


@app.post("/api/vendors", status_code=201)
def create_vendor(body: VendorUpsert):
    name, gstin = _validate_vendor_identity(body.name, body.gstin)
    if body.clear_bank_account:
        raise HTTPException(422, "A new vendor has no saved bank account to clear")
    bank_account = (body.bank_account_number or "").strip() or None
    digits = _account_digits(bank_account)
    bank_last4 = digits[-4:] if len(digits) >= 4 else None
    bank_ifsc = (body.bank_ifsc or "").strip().upper() or None
    with connect() as db:
        if _vendor_for_gstin(db, gstin):
            raise HTTPException(409, "A vendor with this GSTIN already exists")
        vendor_id = f"vendor-{uuid.uuid4()}"
        db.execute(
            "INSERT INTO vendors(id,name,gstin,state_code,address,bank_account_last4,bank_account_number,bank_ifsc,approved) VALUES (?,?,?,?,?,?,?,?,?)",
            (vendor_id, name, gstin, gstin[:2], "", bank_last4, bank_account, bank_ifsc, int(body.approved) if body.approved is not None else None),
        )
        db.commit()
        row = db.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone()
    return _public_vendor(dict(row))


@app.put("/api/vendors/{vendor_id}")
def update_vendor(vendor_id: str, body: VendorUpsert):
    name, gstin = _validate_vendor_identity(body.name, body.gstin)
    fields_set = body.model_fields_set
    if body.clear_bank_account and body.bank_account_number and body.bank_account_number.strip():
        raise HTTPException(422, "Choose either a new bank account or clearing the saved account")
    with connect() as db:
        current = db.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone()
        if not current:
            raise HTTPException(404, "Vendor not found")
        if _vendor_for_gstin(db, gstin, exclude_id=vendor_id):
            raise HTTPException(409, "A vendor with this GSTIN already exists")
        account = current["bank_account_number"]
        last4 = current["bank_account_last4"]
        if body.clear_bank_account:
            account, last4 = None, None
        elif "bank_account_number" in fields_set and body.bank_account_number and body.bank_account_number.strip():
            account = body.bank_account_number.strip()
            digits = _account_digits(account)
            last4 = digits[-4:] if len(digits) >= 4 else None
        if "bank_ifsc" in fields_set:
            ifsc = (body.bank_ifsc or "").strip().upper() or None
        else:
            ifsc = current["bank_ifsc"]
        if "approved" in fields_set:
            approved = int(body.approved) if body.approved is not None else None
        else:
            approved = current["approved"]
        db.execute(
            "UPDATE vendors SET name=?,gstin=?,state_code=?,bank_account_last4=?,bank_account_number=?,bank_ifsc=?,approved=? WHERE id=?",
            (name, gstin, gstin[:2], last4, account, ifsc, approved, vendor_id),
        )
        db.commit()
        row = db.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone()
    return _public_vendor(dict(row))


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
        vendor = _vendor_for_gstin(db, body.draft.supplier_gstin)
        vendor_id = vendor["id"] if vendor else f"vendor-{uuid.uuid4()}"
        if not vendor:
            canonical_gstin = _canonical_gstin(body.draft.supplier_gstin.strip())
            db.execute("INSERT INTO vendors(id,name,gstin,state_code,address,bank_account_last4,bank_account_number,bank_ifsc,approved) VALUES (?,?,?,?,?,?,?,?,?)", (vendor_id, body.draft.supplier_name.strip(), canonical_gstin, canonical_gstin[:2], "", None, None, None, None))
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
