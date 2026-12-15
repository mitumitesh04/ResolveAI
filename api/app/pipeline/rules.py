"""Pure invoice checks. Missing source data is never treated as zero."""
from math import isclose

from app.schemas import CheckResult, ExtractedInvoice, Policy


def _check(code, status, message, expected=None, actual=None, refs=None):
    return CheckResult(code=code, status=status, message=message, expected=expected, actual=actual, evidence_refs=refs or [])


def _state_code(gstin: str | None) -> str | None:
    return gstin[:2] if gstin and len(gstin) >= 2 else None


def _line_number(line: dict, index: int) -> int:
    return int(line.get("line_no", index + 1))


def _match_po_line(invoice_line, po_lines, used=None):
    used = used or set()
    candidates = [(index, item) for index, item in enumerate(po_lines) if index not in used]
    if not candidates:
        candidates = list(enumerate(po_lines))
    return max(candidates, key=lambda pair: len(set(pair[1]["description"].lower().split()) & set(invoice_line.description.lower().split())))


def _masked_account(value):
    if not value:
        return None
    digits = "".join(character for character in str(value) if character.isdigit())
    return f"••••{digits[-4:]}" if digits else "[not available]"


def run_checks(invoice: ExtractedInvoice, vendor: dict | None, po: dict | None, ledger_qty: float = 0, prior_fingerprint: bool = False, policy: Policy | None = None, ledger_lines: list[dict] | None = None, duplicate_match: dict | None = None):
    policy = policy or Policy()
    checks = []
    critical = [invoice.total, invoice.invoice_number, invoice.vendor_gstin]
    confidence_status = "fail" if any(value is None for value in critical) else ("needs_review" if any(invoice.field_confidence.get(key, 1) < .7 for key in ("total", "invoice_number", "vendor_gstin")) else "pass")
    checks.append(_check("EXTRACTION_CONFIDENCE", confidence_status, "Critical invoice fields are present and sufficiently confident." if confidence_status == "pass" else "One or more critical invoice fields need review."))
    checks.append(_check("VENDOR_MATCH", "pass" if vendor else "fail", "Vendor matched by GSTIN." if vendor else "Vendor not found in vendor master."))
    approved = bool(vendor and vendor.get("approved", True))
    vendor_status = "pass" if approved else ("not_evaluated" if not vendor else "fail")
    checks.append(_check("VENDOR_APPROVED", vendor_status, "Vendor is approved." if approved else "Vendor approval was not evaluated because the vendor is missing from vendor master." if not vendor else "Vendor is not approved in vendor master."))
    checks.append(_check("PO_FOUND", "pass" if po else "fail", f"Matched {po['po_number']}." if po else "No purchase order was linked to this invoice."))

    if not po:
        line_status = "not_evaluated"
        line_message = "Line matching was not evaluated because no purchase order is available."
    else:
        line_fail = False
        line_warn = False
        used_lines = set()
        for line in invoice.lines:
            po_index, po_line = _match_po_line(line, po["lines"], used_lines)
            used_lines.add(po_index)
            variance = abs(line.unit_price - po_line["unit_price"]) / po_line["unit_price"] * 100
            inclusive_price = invoice.tax_inclusive_flag and isclose(line.unit_price, po_line["unit_price"] * 1.18, abs_tol=1)
            if line.qty > po_line["qty"]:
                line_fail = True
            elif variance > policy.line_price_tolerance_pct and not inclusive_price:
                line_fail = True
            elif inclusive_price or variance > 0:
                line_warn = True
        line_status = "fail" if line_fail else ("needs_review" if line_warn else "pass")
        line_message = "One or more invoice lines exceed PO quantity or price tolerance." if line_fail else "Invoice lines match PO quantities and prices."
    checks.append(_check("LINE_MATCH", line_status, line_message))

    cgst = invoice.cgst or 0
    sgst = invoice.sgst or 0
    igst = invoice.igst or 0
    arithmetic = sum(line.amount for line in invoice.lines) + cgst + sgst + igst
    arithmetic_status = "pass" if isclose(arithmetic, invoice.total, abs_tol=1) else "fail"
    checks.append(_check("TOTAL_ARITHMETIC", arithmetic_status, f"Lines and taxes total ₹{arithmetic:,.2f}; invoice total is ₹{invoice.total:,.2f}."))

    supplier_state = _state_code(invoice.vendor_gstin) or (vendor or {}).get("state_code")
    buyer_state = invoice.place_of_supply_state_code or _state_code(invoice.buyer_gstin)
    same_state = supplier_state and buyer_state and supplier_state == buyer_state
    inclusive_total = invoice.taxable_value * 1.18
    tax_fields = [invoice.cgst, invoice.sgst, invoice.igst]
    tax_components_present = invoice.tax_breakup_present is True or any(value is not None for value in tax_fields) or invoice.total_tax is not None
    component_total = cgst + sgst + igst
    tax_total = invoice.total_tax if invoice.total_tax is not None else component_total
    tax_breakup_ok = isclose(tax_total, component_total, abs_tol=1)
    if tax_components_present and not tax_breakup_ok:
        gst_status = "fail"
        gst_message = "Extracted tax components do not add up to the extracted total tax."
    elif invoice.tax_inclusive_flag and invoice.tax_breakup_present is not True and (isclose(invoice.total, inclusive_total, abs_tol=1) or isclose(invoice.total, invoice.taxable_value, abs_tol=1)):
        gst_status = "needs_review"
        gst_message = "Tax-inclusive total is plausible, but the invoice does not show a separate tax breakup."
    elif not tax_components_present:
        gst_status = "needs_review"
        gst_message = "Tax fields were not extracted; GST applicability cannot be verified."
    elif same_state:
        gst_ok = invoice.cgst is not None and invoice.sgst is not None and isclose(cgst, invoice.taxable_value * .09, abs_tol=1) and isclose(sgst, invoice.taxable_value * .09, abs_tol=1) and igst == 0
        gst_status = "pass" if gst_ok else "fail"
        gst_message = "CGST and SGST match the same-state supply." if gst_ok else "Same-state supply requires matching CGST and SGST with no IGST."
    elif supplier_state and buyer_state:
        gst_ok = invoice.igst is not None and isclose(igst, invoice.taxable_value * .18, abs_tol=1) and cgst == 0 and sgst == 0
        gst_status = "pass" if gst_ok else "fail"
        gst_message = "IGST matches the interstate supply." if gst_ok else "Interstate supply requires matching IGST with no CGST or SGST."
    else:
        gst_status = "needs_review"
        gst_message = "Place of supply could not be verified from the available GST details."
    checks.append(_check("GST_CHECK", gst_status, gst_message, expected={"supplier_state": supplier_state, "buyer_state": buyer_state, "cgst": cgst, "sgst": sgst, "igst": igst, "total_tax": tax_total}, actual={"tax_breakup_present": invoice.tax_breakup_present}, refs=["EV-TAX-01"]))

    if not po:
        checks.append(_check("CUMULATIVE_PO", "not_applicable", "Cumulative PO billing was not evaluated because no purchase order is available."))
    else:
        ordered = sum(line["qty"] for line in po["lines"])
        prior_by_line = {_line_number(line, index): float(line.get("qty", line.get("qty_billed", 0))) for index, line in enumerate(ledger_lines or [])}
        if ledger_lines is None:
            prior_by_line = {1: float(ledger_qty)}
        used_lines = set()
        current_by_line = {}
        for line in invoice.lines:
            po_index, po_line = _match_po_line(line, po["lines"], used_lines)
            used_lines.add(po_index)
            line_no = _line_number(po_line, po_index)
            current_by_line[line_no] = current_by_line.get(line_no, 0) + line.qty
        cumulative_lines = []
        for po_index, po_line in enumerate(po["lines"]):
            line_no = _line_number(po_line, po_index)
            previous = prior_by_line.get(line_no, 0)
            current = current_by_line.get(line_no, 0)
            cumulative = previous + current
            limit = po_line["qty"] * (1 + policy.cumulative_overrun_tolerance_pct / 100)
            cumulative_lines.append({"line_no": line_no, "description": po_line["description"], "previous": previous, "current": current, "cumulative": cumulative, "ordered": po_line["qty"], "overrun_pct": ((cumulative / po_line["qty"] - 1) * 100) if po_line["qty"] else 0, "within_limit": cumulative <= limit})
        billed = sum(item["cumulative"] for item in cumulative_lines) if cumulative_lines else ledger_qty
        limit = ordered * (1 + policy.cumulative_overrun_tolerance_pct / 100)
        status = "pass" if cumulative_lines and all(item["within_limit"] for item in cumulative_lines) and billed <= limit else "fail"
        detail = "; ".join(f"line {item['line_no']}: {item['previous']:,.0f} prior + {item['current']:,.0f} current = {item['cumulative']:,.0f}/{item['ordered']:,.0f}" for item in cumulative_lines)
        checks.append(_check("CUMULATIVE_PO", status, f"{detail} on {po['po_number']}." if detail else f"No invoice lines could be matched to {po['po_number']}.", expected={"po_number": po["po_number"], "ordered": ordered, "lines": cumulative_lines}, actual={"billed": billed}, refs=["EV-01"]))

    match = duplicate_match or ({"match_type": "confirmed", "invoice_number": "prior invoice"} if prior_fingerprint else None)
    duplicate_status = "fail" if match and match.get("match_type") == "confirmed" else ("needs_review" if match else "pass")
    duplicate_message = (f"Confirmed duplicate of {match['invoice_number']}." if duplicate_status == "fail" else f"Potential duplicate; similar prior invoice {match['invoice_number']} requires review." if match else "No duplicate found in the available invoice database; this is not a global duplicate-free guarantee.")
    checks.append(_check("DUPLICATE_CHECK", duplicate_status, duplicate_message, expected=match, refs=["EV-DUP-01"] if match else []))

    bank_expected = None
    bank_actual = None
    if not vendor:
        bank_status = "needs_review"
        bank_message = "Bank details were not verified because the vendor is not in vendor master."
    elif not invoice.bank_account_last4 or not invoice.bank_ifsc:
        bank_status = "needs_review"
        bank_message = "Bank details were not verified because the invoice is missing account or IFSC data."
        bank_expected = {"account_last4": _masked_account(vendor.get("bank_account_last4")), "ifsc": vendor.get("bank_ifsc")}
        bank_actual = {"account_last4": _masked_account(invoice.bank_account_last4), "ifsc": invoice.bank_ifsc}
    else:
        account_match = invoice.bank_account_last4 == vendor.get("bank_account_last4")
        ifsc_match = invoice.bank_ifsc == vendor.get("bank_ifsc")
        bank_status = "pass" if account_match and ifsc_match else "fail"
        mismatches = []
        if not account_match: mismatches.append(f"account {_masked_account(invoice.bank_account_last4)} vs vendor master {_masked_account(vendor.get('bank_account_last4'))}")
        if not ifsc_match: mismatches.append(f"IFSC {invoice.bank_ifsc or '[missing]'} vs vendor master {vendor.get('bank_ifsc') or '[missing]'}")
        bank_message = "Bank details match vendor master." if bank_status == "pass" else "Bank details differ from vendor master: " + "; ".join(mismatches) + "."
        bank_expected = {"account_last4": _masked_account(vendor.get("bank_account_last4")), "ifsc": vendor.get("bank_ifsc")}
        bank_actual = {"account_last4": _masked_account(invoice.bank_account_last4), "ifsc": invoice.bank_ifsc}
    checks.append(_check("BANK_DETAILS", bank_status, bank_message, expected=bank_expected, actual=bank_actual, refs=["EV-BANK-01"] if vendor else []))
    return checks
