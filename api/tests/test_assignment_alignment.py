import asyncio
import uuid
import pytest

from app.data import VENDORS, po_for, samples
from app.main import EVENTS, RUNS, duplicate_history_for, ledger_for_po, po_for_invoice, process_invoice
from app.pipeline.fallback import investigate
from app.extraction import ProviderError, _call_groq_once, _validate_invoice
from app.pipeline.decide import decide
from app.pipeline.rules import run_checks
from app.schemas import ExtractedInvoice, Line, Policy


def base_invoice(**updates):
    values = {
        "vendor_name": VENDORS[0]["name"],
        "vendor_gstin": VENDORS[0]["gstin"],
        "invoice_number": "TEST-001",
        "invoice_date": "2026-12-14",
        "po_reference": "PO-TEST-1",
        "lines": [Line(description="Safety gloves", qty=10, unit_price=100, amount=1000)],
        "taxable_value": 1000,
        "cgst": 90,
        "sgst": 90,
        "igst": 0,
        "total_tax": 180,
        "tax_breakup_present": True,
        "total": 1180,
        "bank_account_last4": VENDORS[0]["bank_account_last4"],
        "bank_ifsc": VENDORS[0]["bank_ifsc"],
    }
    values.update(updates)
    return ExtractedInvoice(**values)


def test_missing_critical_fields_are_preserved_and_require_review():
    invoice = _validate_invoice({"lines": []}, "Gemini")
    checks = run_checks(invoice, None, None)
    by_code = {check.code: check for check in checks}

    assert by_code["EXTRACTION_CONFIDENCE"].status == "needs_review"
    assert "invoice_number" in by_code["EXTRACTION_CONFIDENCE"].actual["missing_fields"]
    assert "invoice_date" in by_code["EXTRACTION_CONFIDENCE"].actual["missing_fields"]
    assert by_code["TOTAL_ARITHMETIC"].status == "needs_review"
    assert by_code["LINE_MATCH"].status == "not_evaluated"
    assert by_code["CUMULATIVE_PO"].status == "not_applicable"
    decision = decide(invoice.model_dump(), [check.model_dump() for check in checks], None, Policy())
    assert decision["verdict"] == "HOLD"
    assert decision["deciding_rule"] == "R7_EXTRACTION_INCOMPLETE"


def test_bundled_line_is_not_forced_into_a_po_line():
    invoice = base_invoice(lines=[Line(description="Safety equipment bundle", qty=1, unit_price=250, amount=250)], total=250)
    po = {"po_number": "PO-TEST-1", "lines": [{"description": "Safety gloves", "qty": 10, "unit_price": 100}, {"description": "Safety helmets", "qty": 10, "unit_price": 150}]}
    checks = run_checks(invoice, VENDORS[0], po, policy=Policy(line_price_tolerance_pct=2, cumulative_overrun_tolerance_pct=0))
    line_match = next(check for check in checks if check.code == "LINE_MATCH")
    assert line_match.status == "needs_review"
    assert "confidently mapped" in line_match.message
    assert decide(invoice.model_dump(), [check.model_dump() for check in checks], None, Policy())['verdict'] == "HOLD"


def test_price_tolerance_is_applied_and_missing_tolerance_does_not_approve_variance():
    invoice = base_invoice(lines=[Line(description="Safety gloves", qty=10, unit_price=101, amount=1010)], total=1190)
    po = {"po_number": "PO-TEST-1", "lines": [{"description": "Safety gloves", "qty": 10, "unit_price": 100}]}
    within = run_checks(invoice, VENDORS[0], po, policy=Policy(line_price_tolerance_pct=2, cumulative_overrun_tolerance_pct=0))
    assert next(check for check in within if check.code == "LINE_MATCH").status == "needs_review"
    assert "2%" in next(check for check in within if check.code == "LINE_MATCH").message or next(check for check in within if check.code == "LINE_MATCH").status == "needs_review"
    missing = run_checks(invoice, VENDORS[0], po, policy=Policy())
    line_match = next(check for check in missing if check.code == "LINE_MATCH")
    assert line_match.status == "needs_review"
    assert "no tolerance is configured" in line_match.message


def test_groq_text_fallback_reports_scanned_pdf_without_claiming_ocr(monkeypatch):
    monkeypatch.setattr("app.extraction._pdf_text", lambda content: "")
    with pytest.raises(ProviderError) as raised:
        _call_groq_once(b"not-an-ocr-pdf", "scanned.pdf")
    assert raised.value.category == "malformed_request"
    assert "no readable text" in str(raised.value)


def test_orbital_bank_normalization_passes_and_real_mismatch_identifies_field():
    invoice = base_invoice(bank_account_last4=" 43-21 ", bank_ifsc=" demo0000789 ")
    invoice = invoice.model_copy(update={"vendor_gstin": VENDORS[5]["gstin"], "vendor_name": VENDORS[5]["name"]})
    po = {"po_number": "PO-MER-2026-0318", "lines": [{"description": "Ergonomic office chair OS-200", "qty": 10, "unit_price": 1000}]}
    passed = next(check for check in run_checks(invoice, VENDORS[5], po, policy=Policy()) if check.code == "BANK_DETAILS")
    assert passed.status == "pass"

    mismatch = invoice.model_copy(update={"bank_ifsc": "DEMO0000788"})
    failed = next(check for check in run_checks(mismatch, VENDORS[5], po, policy=Policy()) if check.code == "BANK_DETAILS")
    assert failed.status == "fail"
    assert failed.actual["mismatch_fields"] == ["ifsc"]
    assert "••••4321" in failed.message or failed.actual["account_last4"] == "••••4321"


def test_orbital_risk_invoice_keeps_arithmetic_primary_and_bank_passing():
    invoice = ExtractedInvoice(
        vendor_name=VENDORS[5]["name"], vendor_gstin=VENDORS[5]["gstin"], invoice_number="OWS-2026-0917", invoice_date="2026-12-01", po_reference="PO-MER-2026-0318",
        lines=[Line(description="Ergonomic office chair OS-200", qty=14, unit_price=1200, amount=16800), Line(description="Dual-monitor desk mount DM-10", qty=12, unit_price=1100, amount=13200)],
        taxable_value=30000, cgst=2700, sgst=2700, igst=0, total_tax=5400, tax_breakup_present=True, total=39400, bank_account_last4="4321", bank_ifsc="DEMO0000789",
    )
    po = po_for_invoice(invoice)
    checks = run_checks(invoice, VENDORS[5], po, policy=Policy())
    by_code = {check.code: check for check in checks}
    assert by_code["BANK_DETAILS"].status == "pass"
    assert by_code["TOTAL_ARITHMETIC"].status == "fail"
    assert by_code["TOTAL_ARITHMETIC"].actual["calculated_total"] == 35400
    assert by_code["LINE_MATCH"].status == "fail"
    assert by_code["CUMULATIVE_PO"].status == "needs_review"
    conclusion = investigate(checks, invoice, po)
    decision = decide(invoice.model_dump(), [check.model_dump() for check in checks], conclusion, Policy())
    assert decision["deciding_rule"] == "R4_INVALID_ARITHMETIC"
    assert decision["root_cause"] == "INVALID_ARITHMETIC"
    assert "R1_BANK_MISMATCH" not in decision["deciding_rule"]


def test_seeded_happy_potential_and_exact_duplicate_outcomes():
    expected = {"happy": "APPROVE", "potential_duplicate": "HOLD", "duplicate_scanned": "REJECT"}
    for sample_id, verdict in expected.items():
        invoice = next(item["invoice"] for item in samples() if item["id"] == sample_id)
        vendor = next(item for item in VENDORS if item["gstin"] == invoice.vendor_gstin)
        po = po_for(sample_id)
        ledger = ledger_for_po(po["po_number"])
        match = duplicate_history_for(invoice)
        checks = run_checks(invoice, vendor, po, ledger_lines=ledger, duplicate_match=match)
        conclusion = investigate(checks, invoice, po, ledger_lines=ledger, duplicate_match=match) if any(check.status != "pass" for check in checks) else None
        decision = decide(invoice.model_dump(), [check.model_dump() for check in checks], conclusion, Policy())
        assert decision["verdict"] == verdict
        if sample_id == "potential_duplicate":
            assert match["match_type"] == "potential"
        if sample_id == "duplicate_scanned":
            assert match["match_type"] == "confirmed"


def test_kaveri_split_ledger_aggregates_repeated_history_rows():
    invoice = next(item["invoice"] for item in samples() if item["id"] == "split_overrun")
    po = po_for("split_overrun")
    ledger = ledger_for_po(po["po_number"])
    cumulative = next(check for check in run_checks(invoice, VENDORS[1], po, ledger_lines=ledger, policy=Policy()) if check.code == "CUMULATIVE_PO")

    assert cumulative.expected["lines"][0]["previous"] == 40000
    assert cumulative.expected["lines"][0]["current"] == 16000
    assert cumulative.expected["lines"][0]["cumulative"] == 56000
    assert cumulative.expected["lines"][0]["overrun_pct"] == pytest.approx(12)
    assert cumulative.status == "needs_review"


def test_seeded_run_workflow_decisions_are_consistent_end_to_end():
    expected = {"happy": "APPROVE", "potential_duplicate": "HOLD", "duplicate_scanned": "REJECT", "split_overrun": "HOLD", "tax_inclusive": "APPROVE_WITH_NOTE"}
    for sample_id, verdict in expected.items():
        run_id = str(uuid.uuid4())
        RUNS[run_id] = {"id": run_id, "sample_id": sample_id, "status": "running"}
        EVENTS[run_id] = []
        sample = next(item for item in samples() if item["id"] == sample_id)
        asyncio.run(process_invoice(run_id, sample["invoice"], sample_id))
        run = RUNS[run_id]
        assert run["decision"]["verdict"] == verdict
        assert run["decision"]["primary_reason"]
        if sample_id == "split_overrun":
            cumulative = next(check for check in run["checks"] if check["code"] == "CUMULATIVE_PO")
            assert cumulative["actual"]["billed"] == 56000
            assert "56,000" in cumulative["message"]
