from app.data import VENDORS
from app.main import duplicate_history_for, ledger_for_po, po_for_invoice
from app.pipeline.rules import run_checks
from app.schemas import ExtractedInvoice, Line


def cedar_invoice():
    return ExtractedInvoice(
        vendor_name=VENDORS[4]["name"],
        vendor_gstin=VENDORS[4]["gstin"],
        invoice_number="CS-2026-1184",
        invoice_date="2026-12-14",
        po_reference="PO-CS-2026-0441",
        lines=[
            Line(description="Ergonomic office chair – CS-E200", qty=20, unit_price=1500, amount=30000),
            Line(description="Dual-monitor desk mount – CS-DM10", qty=10, unit_price=1000, amount=10000),
        ],
        taxable_value=40000,
        cgst=3600,
        sgst=3600,
        total_tax=7200,
        tax_breakup_present=True,
        total=47200,
        bank_account_last4="9123",
        bank_ifsc="DEMO0000456",
    )


def test_cedar_po_ledger_is_line_level_and_not_double_counted():
    invoice = cedar_invoice()
    po = po_for_invoice(invoice)
    ledger = ledger_for_po(po["po_number"])

    checks = run_checks(invoice, VENDORS[4], po, ledger_lines=ledger)
    cumulative = next(check for check in checks if check.code == "CUMULATIVE_PO")

    assert cumulative.status == "pass"
    assert cumulative.actual["billed"] == 50
    assert [(line["line_no"], line["previous"], line["current"], line["cumulative"]) for line in cumulative.expected["lines"]] == [
        (1, 10, 20, 30),
        (2, 10, 10, 20),
    ]


def test_duplicate_history_returns_prior_invoice_evidence():
    invoice = next(item["invoice"] for item in __import__("app.data", fromlist=["samples"]).samples() if item["id"] == "duplicate_scanned")
    match = duplicate_history_for(invoice)

    assert match["match_type"] == "confirmed"
    assert match["invoice_number"] == "SIS/26-27/0171"
