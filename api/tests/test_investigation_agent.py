from app import extraction
from app.pipeline import investigation
from app.pipeline.decide import decide
from app.pipeline.investigation import InvestigationUnavailable, investigate_exceptions
from app.pipeline.rules import invoice_arithmetic, run_checks
from app.schemas import CheckResult, ExtractedInvoice, Line, Policy


def fake_model(response):
    calls = []

    def call(content, _emit):
        calls.append(content)
        return {"provider": "test-provider", "result": response}

    return call, calls


def invoice(**updates):
    values = {
        "invoice_number": "INV-TEST",
        "vendor_gstin": "29TESTGSTIN",
        "po_reference": "PO-TEST",
        "lines": [Line(description="Office chair", qty=3, unit_price=100, amount=300)],
        "taxable_value": 300,
        "cgst": 27,
        "sgst": 27,
        "igst": 0,
        "total_tax": 54,
        "tax_breakup_present": True,
        "total": 354,
    }
    values.update(updates)
    return ExtractedInvoice(**values)


def check(code, status="fail", expected=None, actual=None):
    return CheckResult(code=code, status=status, message=f"{code} requires investigation.", expected=expected, actual=actual)


def synthesis_for(count, **response_overrides):
    response = {
        "findings": [
            {
                "step_index": index,
                "finding": "The retrieved source record establishes the relevant details.",
                "uncertainty": "",
                "impact": "",
                "resolved": True,
                "evidence_refs": [f"EV-INV-{index + 1:02d}"],
            }
            for index in range(count)
        ],
        "explanation": "Retrieved records were compared with the deterministic checks.",
    }
    response.update(response_overrides)
    return response


def test_exception_mapping_reuses_each_cached_source_once_and_records_real_evidence():
    current_invoice = invoice()
    invoked = []
    events = []
    records = {
        "get_vendor_master": {"found": True, "vendor": {"name": "Example Vendor", "approved": None, "bank_account_last4": None, "bank_ifsc": None}},
        "get_po_record": {"found": True, "record": {"po_number": "PO-TEST", "lines": [{"description": "Office chair", "qty": 2, "unit_price": 100}], "ledger": [{"invoice_number": "PRIOR", "line_no": 1, "qty": 1}]}},
        "calculate_invoice_arithmetic": {"lines": [], "calculated_total": 354, "total_matches_calculation": False},
        "search_invoice_history": {"found": True, "matches": [{"match_type": "confirmed", "invoice_number": "INV-TEST"}]},
    }
    tools = {
        name: {
            "source": name.replace("_", " "),
            "handler": lambda arguments, name=name: invoked.append((name, arguments)) or records[name],
        }
        for name in records
    }
    checks = [
        check("VENDOR_APPROVED", "needs_review"),
        check("BANK_DETAILS", "needs_review"),
        check("LINE_MATCH"),
        check("CUMULATIVE_PO"),
        check("TOTAL_ARITHMETIC"),
        check("DUPLICATE_CHECK"),
    ]
    model, model_calls = fake_model(synthesis_for(4))

    result = investigate_exceptions(checks, current_invoice, tools, lambda kind, payload: events.append((kind, payload)), model)

    assert [name for name, _ in invoked] == [
        "get_vendor_master",
        "get_po_record",
        "calculate_invoice_arithmetic",
        "search_invoice_history",
    ]
    assert invoked[-1][1] == {"vendor_gstin": "29TESTGSTIN", "invoice_number": "INV-TEST"}
    assert len(model_calls) == 1
    assert len(model_calls[0]["tool_results"]) == 4
    assert [step["status"] for step in result["steps"]] == ["issue_identified"] * 4
    assert all(step["evidence_refs"] == [step["evidence_id"]] for step in result["steps"])
    assert [item["tool"] for item in result["evidence"]] == list(records)
    assert len([payload for kind, payload in events if kind == "agent_step" and payload["kind"] == "tool_call"]) == 4
    assert len([payload for kind, payload in events if kind == "agent_step" and payload["kind"] == "tool_result"]) == 4
    assert result["conclusion"]["validated"] is True


def test_po_line_and_cumulative_checks_share_one_record_without_a_ledger_query():
    calls = []
    po_record = {
        "found": True,
        "record": {
            "po_number": "PO-TEST",
            "lines": [{"description": "Office chair", "qty": 3, "unit_price": 90}],
            "ledger": [{"invoice_number": "PREVIOUS", "line_no": 1, "qty": 2}],
        },
    }
    model, _ = fake_model(synthesis_for(1))
    result = investigate_exceptions(
        [check("LINE_MATCH"), check("CUMULATIVE_PO")],
        invoice(),
        {"get_po_record": {"source": "PO and cumulative billing record", "handler": lambda args: calls.append(args) or po_record}},
        lambda *_args: None,
        model,
    )

    assert calls == [{"po_number": "PO-TEST"}]
    assert result["steps"][0]["check_codes"] == ["LINE_MATCH", "CUMULATIVE_PO"]
    assert result["evidence"][0]["data"]["record"]["ledger"][0]["qty"] == 2
    assert result["steps"][0]["status"] == "issue_identified"


def test_missing_vendor_approval_and_bank_details_are_reported_from_vendor_evidence():
    vendor = {"found": True, "vendor": {"name": "Example Vendor", "approved": None, "bank_account_last4": None, "bank_ifsc": None}}
    model, _ = fake_model(synthesis_for(1))
    result = investigate_exceptions(
        [
            check("VENDOR_MATCH", "pass"),
            check("VENDOR_APPROVED", "needs_review"),
            check("BANK_DETAILS", "needs_review"),
        ],
        invoice(),
        {"get_vendor_master": {"source": "Vendor master", "handler": lambda _args: vendor}},
        lambda *_args: None,
        model,
    )

    assert result["steps"][0]["status"] == "issue_identified"
    assert result["steps"][0]["check_codes"] == ["VENDOR_APPROVED", "BANK_DETAILS"]
    assert result["evidence"][0]["data"]["vendor"]["approved"] is None
    finding = result["steps"][0]["finding"]
    assert "Vendor record exists." in finding
    assert "GSTIN matches the invoice." in finding
    assert "Approval is not recorded." in finding
    assert "bank account and IFSC are unavailable in vendor master." in finding
    assert "Approval eligibility cannot be confirmed" in result["steps"][0]["uncertainty"]
    assert "Payment eligibility cannot be confirmed" in result["steps"][0]["impact"]
    assert result["steps"][0]["evidence_refs"] == [result["evidence"][0]["evidence_id"]]


def test_vendor_finding_uses_present_approval_and_bank_evidence():
    vendor = {
        "found": True,
        "vendor": {
            "name": "Another Vendor",
            "gstin": "29TESTGSTIN",
            "approved": True,
            "bank_account_last4": "1234",
            "bank_ifsc": "TEST0001234",
        },
    }
    model, _ = fake_model(synthesis_for(1))
    result = investigate_exceptions(
        [
            check("VENDOR_MATCH", "pass"),
            check("VENDOR_APPROVED", "pass"),
            check("BANK_DETAILS", "needs_review"),
        ],
        invoice(),
        {"get_vendor_master": {"source": "Vendor master", "handler": lambda _args: vendor}},
        lambda *_args: None,
        model,
    )

    finding = result["steps"][0]["finding"]
    assert "GSTIN matches the invoice." in finding
    assert "Approval is recorded." in finding
    assert "Bank account and IFSC are recorded in vendor master." in finding
    assert "Invoice bank details are incomplete" in result["steps"][0]["uncertainty"]


def test_missing_source_record_is_not_treated_as_verified_evidence():
    model, _ = fake_model(synthesis_for(1))
    result = investigate_exceptions(
        [check("PO_FOUND")],
        invoice(),
        {"get_po_record": {"source": "PO master", "handler": lambda _args: {"queried": True, "found": False, "record": None}}},
        lambda *_args: None,
        model,
    )

    assert result["steps"][0]["status"] == "no_records_found"
    assert result["steps"][0]["resolved"] is False
    assert result["steps"][0]["outcome"] == "not_found"


def test_tool_failure_and_missing_lookup_identifier_are_not_claimed_as_success():
    def failed_tool(_args):
        raise OSError("database unavailable")

    model, _ = fake_model(synthesis_for(1))
    result = investigate_exceptions(
        [check("VENDOR_MATCH")],
        invoice(vendor_gstin=None),
        {"get_vendor_master": {"source": "Vendor master", "handler": failed_tool}},
        lambda *_args: None,
        model,
    )

    assert result["steps"][0]["outcome"] == "failed"
    assert result["steps"][0]["status"] == "investigation_unavailable"
    assert result["steps"][0]["resolved"] is False


def test_arithmetic_validation_and_investigation_share_the_same_calculation():
    mismatched_invoice = invoice(total=400)
    arithmetic = invoice_arithmetic(mismatched_invoice)
    checks = run_checks(mismatched_invoice, None, None, arithmetic_result=arithmetic)
    arithmetic_check = next(item for item in checks if item.code == "TOTAL_ARITHMETIC")
    model, _ = fake_model(synthesis_for(1))
    result = investigate_exceptions(
        [arithmetic_check],
        mismatched_invoice,
        {"calculate_invoice_arithmetic": {"source": "Extracted invoice arithmetic", "handler": lambda _args: arithmetic}},
        lambda *_args: None,
        model,
    )

    assert arithmetic_check.status == "fail"
    assert arithmetic_check.actual["calculated_total"] == result["evidence"][0]["data"]["calculated_total"] == 354
    assert result["steps"][0]["status"] == "issue_identified"


def test_cumulative_overrun_and_duplicate_exceptions_use_evidence_references():
    model, _ = fake_model(synthesis_for(2))
    results = {
        "get_po_record": {"found": True, "record": {"po_number": "PO-TEST", "lines": [], "ledger": []}},
        "search_invoice_history": {"found": True, "matches": [{"match_type": "confirmed", "invoice_number": "INV-TEST"}]},
    }
    result = investigate_exceptions(
        [check("CUMULATIVE_PO"), check("DUPLICATE_CHECK")],
        invoice(),
        {name: {"source": name, "handler": lambda _args, name=name: results[name]} for name in results},
        lambda *_args: None,
        model,
    )

    assert [step["status"] for step in result["steps"]] == ["issue_identified", "issue_identified"]
    assert [step["evidence_refs"] for step in result["steps"]] == [[step["evidence_id"]] for step in result["steps"]]


def test_synthesis_failure_preserves_completed_source_evidence():
    def unavailable(_content, _emit):
        raise InvestigationUnavailable("provider unavailable")

    events = []
    result = investigate_exceptions(
        [check("CUMULATIVE_PO")],
        invoice(),
        {"get_po_record": {"source": "PO and billing record", "handler": lambda _args: {"found": True, "record": {"ledger": [{"qty": 2}]}}}},
        lambda kind, payload: events.append((kind, payload)),
        unavailable,
    )

    assert result["status"] == "unavailable"
    assert result["evidence"][0]["data"]["record"]["ledger"][0]["qty"] == 2
    assert result["steps"][0]["status"] == "investigation_unavailable"
    assert any(kind == "investigation_step" for kind, _ in events)
    assert result["conclusion"]["validated"] is False


def test_tax_inclusive_reconciliation_remains_subject_to_deterministic_policy():
    tax_invoice = invoice(tax_inclusive_flag=True, tax_breakup_present=False)
    arithmetic = invoice_arithmetic(tax_invoice)
    checks = [check("TOTAL_ARITHMETIC", "pass"), check("GST_CHECK", "needs_review")]
    model, _ = fake_model(synthesis_for(1, root_cause="TAX_INCLUSIVE_PRESENTATION", confidence=0.9))
    result = investigate_exceptions(
        checks,
        tax_invoice,
        {"calculate_invoice_arithmetic": {"source": "Extracted invoice arithmetic", "handler": lambda _args: arithmetic}},
        lambda *_args: None,
        model,
    )

    assert result["conclusion"]["root_cause"] == "TAX_INCLUSIVE_PRESENTATION"
    assert decide(tax_invoice.model_dump(), [item.model_dump() for item in checks], result["conclusion"], Policy(accept_tax_inclusive_reconciliation=True))["verdict"] == "APPROVE_WITH_NOTE"
    assert decide(tax_invoice.model_dump(), [item.model_dump() for item in checks], result["conclusion"], Policy(accept_tax_inclusive_reconciliation=False))["verdict"] == "HOLD"
    assert decide(tax_invoice.model_dump(), [item.model_dump() for item in checks], None, Policy(accept_tax_inclusive_reconciliation=True))["verdict"] == "APPROVE_WITH_NOTE"


def test_tax_inclusive_reconciliation_cannot_override_a_deterministic_failure():
    tax_invoice = invoice(tax_inclusive_flag=True, tax_breakup_present=False)
    arithmetic = invoice_arithmetic(tax_invoice)
    checks = [check("LINE_MATCH"), check("GST_CHECK", "needs_review")]
    model, _ = fake_model(synthesis_for(2, root_cause="TAX_INCLUSIVE_PRESENTATION", confidence=1))
    tools = {
        "get_po_record": {"source": "PO record", "handler": lambda _args: {"found": True, "record": {"lines": []}}},
        "calculate_invoice_arithmetic": {"source": "Arithmetic", "handler": lambda _args: arithmetic},
    }
    result = investigate_exceptions(checks, tax_invoice, tools, lambda *_args: None, model)
    decision = decide(tax_invoice.model_dump(), [item.model_dump() for item in checks], result["conclusion"], Policy())

    assert result["conclusion"]["root_cause"] == "TAX_INCLUSIVE_PRESENTATION"
    assert decision["verdict"] == "HOLD"
    assert decision["deciding_rule"] == "R12_LINE_MISMATCH"


def test_transient_provider_outage_retries_and_records_one_synthesis_phase(monkeypatch):
    monkeypatch.setattr(investigation.settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(investigation.settings, "groq_api_key", None)
    monkeypatch.setattr(extraction, "RETRY_DELAYS", (0, 0))
    calls = []

    def request_provider(provider, _prompt):
        calls.append(provider)
        if len(calls) == 1:
            raise extraction.ProviderError(provider, 503, "outage", "temporarily unavailable", True)
        return {"findings": []}

    monkeypatch.setattr(investigation, "_request_provider", request_provider)
    events = []
    result = investigation._configured_model_call({"checks": [], "invoice": {}, "tool_results": []}, lambda kind, payload: events.append((kind, payload)))

    assert calls == ["gemini", "gemini"]
    assert result["provider"] == "gemini"
    llm_calls = [payload for kind, payload in events if kind == "llm_call"]
    assert [payload["attempt"] for payload in llm_calls] == [1, 2]
    assert {payload["phase"] for payload in llm_calls} == {"synthesis"}
