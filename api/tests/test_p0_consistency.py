import json

import pytest
from fastapi import HTTPException

from app import db as database
from app.data import VENDORS
from app.main import action_title, create_vendor, duplicate_history_for, ledger_for_po, list_vendors, po_for_invoice, po_record, update_vendor, vendor_for
from app.pipeline.rules import run_checks
from app.schemas import ExtractedInvoice, Line, VendorUpsert


@pytest.fixture
def isolated_database(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "resolveai.db")
    database.initialize_db().close()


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


def matching_invoice(invoice_number="INV-42/26", vendor_gstin="29ABC1234567X1Z5", po_reference="PO-TEST-01"):
    return ExtractedInvoice(
        vendor_name="Test Supplier",
        vendor_gstin=vendor_gstin,
        invoice_number=invoice_number,
        po_reference=po_reference,
        lines=[Line(description="Office chair", qty=3, unit_price=100, amount=300)],
        taxable_value=300,
        cgst=27,
        sgst=27,
        igst=0,
        total_tax=54,
        tax_breakup_present=True,
        total=354,
    )


def insert_history(extraction, run_id="prior-run"):
    with database.connect() as db:
        db.execute(
            "INSERT INTO runs(id,status,extraction_json) VALUES (?,?,?)",
            (run_id, "completed", json.dumps(extraction)),
        )
        db.commit()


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


def test_duplicate_history_normalizes_invoice_numbers_and_gstins(isolated_database):
    invoice = matching_invoice("INV 42-26")
    insert_history({
        "invoice_number": "inv/42-26",
        "vendor_gstin": "29abc-1234567x1z5",
        "total": invoice.total,
        "lines": [line.model_dump() for line in invoice.lines],
    })

    match = duplicate_history_for(invoice)

    assert match["match_type"] == "confirmed"


def test_new_duplicate_submission_is_distinguished_from_retrying_its_existing_run(isolated_database):
    invoice = matching_invoice()
    insert_history(invoice.model_dump(mode="json"), run_id="existing-run")

    new_submission_match = duplicate_history_for(invoice)
    new_submission_check = next(
        check for check in run_checks(invoice, None, None, duplicate_match=new_submission_match)
        if check.code == "DUPLICATE_CHECK"
    )
    assert new_submission_match["match_type"] == "confirmed"
    assert new_submission_check.status == "fail"

    with database.connect() as db:
        db.execute(
            "UPDATE runs SET status = 'running', extraction_json = NULL WHERE id = ?",
            ("existing-run",),
        )
        db.commit()
    reprocessing_match = duplicate_history_for(invoice)
    reprocessing_check = next(
        check for check in run_checks(invoice, None, None, duplicate_match=reprocessing_match)
        if check.code == "DUPLICATE_CHECK"
    )
    assert reprocessing_match is None
    assert reprocessing_check.status == "pass"


def test_same_number_for_another_vendor_is_not_a_duplicate(isolated_database):
    invoice = matching_invoice()
    insert_history({
        "invoice_number": "INV 42-26",
        "vendor_gstin": "27XYZ9876543A1Z2",
        "total": invoice.total,
        "lines": [line.model_dump() for line in invoice.lines],
    })

    match = duplicate_history_for(invoice)
    duplicate_check = next(
        check for check in run_checks(invoice, None, None, duplicate_match=match)
        if check.code == "DUPLICATE_CHECK"
    )

    assert match["match_type"] == "different_vendor"
    assert duplicate_check.status == "pass"
    assert "different vendor" in duplicate_check.message


def test_same_vendor_similar_invoice_is_a_potential_duplicate(isolated_database):
    invoice = matching_invoice()
    insert_history({
        "invoice_number": "INV-41/26",
        "vendor_gstin": "29abc1234567x1z5",
        "total": invoice.total,
        "lines": [line.model_dump() for line in invoice.lines],
    })

    assert duplicate_history_for(invoice)["match_type"] == "potential"


@pytest.mark.parametrize(
    ("invoice_description", "po_description"),
    [
        ("Unapproved handling/service fee", "Office chair"),
        ("Service fee", "Office chair service"),
    ],
)
def test_unmatched_and_low_similarity_invoice_lines_are_reported_as_extra(invoice_description, po_description):
    invoice = matching_invoice().model_copy(update={
        "lines": [
            Line(description="Office chair", qty=3, unit_price=100, amount=300),
            Line(description=invoice_description, qty=1, unit_price=75, amount=75),
        ],
    })
    po = {"po_number": "PO-TEST-01", "lines": [{"description": po_description, "qty": 10, "unit_price": 100}]}

    check = next(check for check in run_checks(invoice, None, po) if check.code == "LINE_MATCH")

    assert check.status == "fail"
    assert "line 2" in check.message
    assert invoice_description in check.message
    assert "75.00" in check.message
    assert check.actual["unmatched_invoice_lines"] == [{
        "line_no": 2,
        "description": invoice_description,
        "amount": 75,
        "similarity": 0.0 if invoice_description.startswith("Unapproved") else 0.25,
    }]
    assert "EV-PO-01" in check.evidence_refs


def test_similar_description_tie_remains_ambiguous_not_unmatched():
    invoice = matching_invoice().model_copy(update={
        "lines": [Line(description="Office chair", qty=3, unit_price=100, amount=300)],
    })
    po = {
        "po_number": "PO-TEST-01",
        "lines": [
            {"description": "Office chair model A", "qty": 10, "unit_price": 100},
            {"description": "Office chair model B", "qty": 10, "unit_price": 100},
        ],
    }

    check = next(check for check in run_checks(invoice, None, po) if check.code == "LINE_MATCH")

    assert check.status == "needs_review"
    assert "confidently mapped" in check.message
    assert "Unmatched" not in check.message
    assert check.actual["unmatched_invoice_lines"] == []


def test_action_title_recommends_specific_duplicate_and_vendor_follow_up():
    cases = [
        (
            {"deciding_rule": "R2_EXACT_DUPLICATE", "verdict": "REJECT"},
            [],
            "Verify the previous invoice before payment",
        ),
        (
            {"deciding_rule": "R15_NEEDS_REVIEW", "verdict": "HOLD"},
            [{"code": "VENDOR_APPROVED", "status": "needs_review"}],
            "Request approval from the procurement team",
        ),
        (
            {"deciding_rule": "R15_NEEDS_REVIEW", "verdict": "HOLD"},
            [{"code": "BANK_DETAILS", "status": "needs_review"}],
            "Complete vendor banking verification",
        ),
        (
            {"deciding_rule": "R15_NEEDS_REVIEW", "verdict": "HOLD"},
            [
                {"code": "VENDOR_APPROVED", "status": "needs_review"},
                {"code": "BANK_DETAILS", "status": "needs_review"},
            ],
            "Request approval from the procurement team and complete vendor banking verification",
        ),
    ]

    for decision, checks, expected in cases:
        assert action_title(decision, None, checks) == expected


def test_vendor_and_po_lookups_use_persisted_records(isolated_database):
    invoice = matching_invoice()
    with database.connect() as db:
        db.execute(
            "INSERT INTO vendors(id,name,gstin,state_code,approved) VALUES (?,?,?,?,?)",
            ("V-TEST", "Test Supplier", "29ABC1234567X1Z5", "29", 1),
        )
        db.execute(
            "INSERT INTO purchase_orders(id,po_number,vendor_id,status,lines_json,amendments_json) VALUES (?,?,?,?,?,?)",
            ("PO-TEST-01", "PO-TEST-01", "V-TEST", "open", json.dumps([{"description": "Office chair", "qty": 3, "unit_price": 100}]), "[]"),
        )
        db.commit()

    assert vendor_for(invoice)["id"] == "V-TEST"
    assert po_for_invoice(invoice)["po_number"] == "PO-TEST-01"
    assert po_record("PO-TEST-01")["vendor"]["id"] == "V-TEST"


def test_vendor_lookup_does_not_use_stale_seed_after_gstin_is_updated(isolated_database):
    invoice = matching_invoice(vendor_gstin=VENDORS[0]["gstin"])
    with database.connect() as db:
        db.execute("UPDATE vendors SET gstin=? WHERE id=?", ("27ZZZ1111111A1Z1", VENDORS[0]["id"]))
        db.commit()

    assert vendor_for(invoice) is None


def test_absent_vendor_and_po_are_not_synthesized(isolated_database):
    invoice = matching_invoice(vendor_gstin="27ZZZ1111111A1Z1", po_reference="PO-ABSENT")

    assert vendor_for(invoice) is None
    assert po_for_invoice(invoice) is None
    assert po_record("PO-ABSENT") is None


def test_vendor_master_crud_masks_data_persists_and_invoice_uses_latest_normalized_gstin(isolated_database):
    created = create_vendor(VendorUpsert(
        name="Verification Supplier",
        gstin="29 abc-1234567x1z5",
        approved=True,
        bank_account_number="1234 5678 9012",
        bank_ifsc="hdfc0001234",
    ))
    assert created["bank_account_last4"] == "9012"
    assert created["bank_account_present"] is True
    assert "bank_account_number" not in created

    invoice = matching_invoice(vendor_gstin="29ABC1234567X1Z5").model_copy(
        update={"bank_account_number": "123456789012", "bank_ifsc": "HDFC0001234"}
    )
    saved_vendor = vendor_for(invoice)
    assert saved_vendor["approved"] is True
    assert saved_vendor["bank_account_number"] == "1234 5678 9012"
    initial_checks = {check.code: check for check in run_checks(invoice, saved_vendor, None)}
    assert initial_checks["VENDOR_APPROVED"].status == "pass"
    assert initial_checks["BANK_DETAILS"].status == "pass"

    database.initialize_db().close()
    update_vendor(created["id"], VendorUpsert(
        name="Verification Supplier Updated",
        gstin="29-ABC1234567X1Z5",
        approved=None,
        bank_ifsc=None,
        clear_bank_account=True,
    ))
    database.initialize_db().close()

    latest = vendor_for(invoice)
    assert latest["name"] == "Verification Supplier Updated"
    assert latest["approved"] is None
    assert latest["bank_account_number"] is None
    updated_checks = {check.code: check for check in run_checks(invoice, latest, None)}
    assert updated_checks["VENDOR_APPROVED"].status == "needs_review"
    assert updated_checks["BANK_DETAILS"].status == "needs_review"
    listed = next(vendor for vendor in list_vendors("29 abc-1234567x1z5") if vendor["id"] == created["id"])
    assert listed["bank_account_present"] is False
    assert "bank_account_number" not in listed


def test_vendor_create_reports_missing_gstin_clearly(isolated_database):
    with pytest.raises(HTTPException) as error:
        create_vendor(VendorUpsert(name="Supplier without GSTIN", gstin=None))

    assert error.value.status_code == 422
    assert "Supplier GSTIN is required" in error.value.detail


def test_vendor_approval_and_bank_validation_statuses():
    invoice = matching_invoice().model_copy(
        update={"bank_account_last4": "9012", "bank_ifsc": "HDFC0001234"}
    )
    vendor = {"approved": True, "bank_account_last4": "9012", "bank_ifsc": "HDFC0001234"}

    def checks_for(record):
        return {check.code: check for check in run_checks(invoice, record, None)}

    approved = checks_for(vendor)
    assert approved["VENDOR_APPROVED"].status == "pass"
    assert approved["BANK_DETAILS"].status == "pass"

    pending = checks_for({"approved": None, "bank_account_last4": None, "bank_ifsc": None})
    assert pending["VENDOR_APPROVED"].status == "needs_review"
    assert pending["BANK_DETAILS"].status == "needs_review"

    rejected = checks_for({**vendor, "approved": False})
    assert rejected["VENDOR_APPROVED"].status == "fail"

    incomplete = checks_for({"approved": True, "bank_account_last4": None, "bank_ifsc": "HDFC0001234"})
    assert incomplete["BANK_DETAILS"].status == "needs_review"

    invalid = checks_for({"approved": True, "bank_account_number": "12345", "bank_ifsc": "NOT-AN-IFSC"})
    assert invalid["BANK_DETAILS"].status == "fail"
    assert "vendor_account_number" in invalid["BANK_DETAILS"].actual["invalid_fields"]
    invalid_ifsc = checks_for({"approved": True, "bank_account_number": "123456789012", "bank_ifsc": "NOT-AN-IFSC"})
    assert invalid_ifsc["BANK_DETAILS"].status == "fail"
    assert "vendor_ifsc" in invalid_ifsc["BANK_DETAILS"].actual["invalid_fields"]


def test_existing_vendor_table_migrates_to_store_full_account_numbers(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "legacy.db")
    with database.connect() as db:
        db.execute(
            "CREATE TABLE vendors(id TEXT PRIMARY KEY,name TEXT,gstin TEXT,state_code TEXT,address TEXT,bank_account_last4 TEXT,bank_ifsc TEXT,approved INTEGER)"
        )
        db.commit()

    database.initialize_db().close()

    with database.connect() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(vendors)")}
    assert "bank_account_number" in columns
