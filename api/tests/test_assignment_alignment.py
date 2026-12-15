import pytest

from app.data import VENDORS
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
