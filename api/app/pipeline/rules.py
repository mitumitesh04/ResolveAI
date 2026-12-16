"""Pure invoice checks. Missing source data is never treated as zero."""
from math import isclose
import re

from app.schemas import CheckResult, ExtractedInvoice, Policy

LINE_MATCH_SIMILARITY_THRESHOLD = 0.35


def _check(code, status, message, expected=None, actual=None, refs=None):
    return CheckResult(code=code, status=status, message=message, expected=expected, actual=actual, evidence_refs=refs or [])


def _state_code(gstin: str | None) -> str | None:
    return gstin[:2] if gstin and len(gstin) >= 2 else None


def _line_number(line: dict, index: int) -> int:
    return int(line.get("line_no", index + 1))


def _match_po_line(invoice_line, po_lines, used=None):
    if not invoice_line.description:
        return None, None, 0.0, True, False
    invoice_tokens = set(re.findall(r"[a-z0-9]+", invoice_line.description.casefold()))
    if not invoice_tokens:
        return None, None, 0.0, True, False
    used = used or set()
    candidates = [(index, item) for index, item in enumerate(po_lines) if index not in used]
    if not candidates:
        candidates = list(enumerate(po_lines))
    if not candidates:
        return None, None, 0.0, False, True

    scored = []
    for index, item in candidates:
        po_tokens = set(re.findall(r"[a-z0-9]+", str(item.get("description") or "").casefold()))
        union = invoice_tokens | po_tokens
        similarity = len(invoice_tokens & po_tokens) / len(union) if union else 0.0
        scored.append((index, item, similarity))
    best_score = max(score for _, _, score in scored)
    best = [(index, item) for index, item, score in scored if score == best_score]
    if best_score < LINE_MATCH_SIMILARITY_THRESHOLD:
        return None, None, best_score, False, True
    return best[0][0], best[0][1], best_score, len(best) > 1, False


def _masked_account(value):
    if not value:
        return None
    digits = "".join(character for character in str(value) if character.isdigit())
    return f"••••{digits[-4:]}" if len(digits) >= 4 else "••••"


def _normalize_account(value):
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    return digits or None


def _normalize_ifsc(value):
    if value is None:
        return None
    normalized = re.sub(r"\s+", "", str(value)).upper()
    return normalized or None


def _valid_account(value, allow_last4=False):
    if value is None:
        return False
    raw = str(value).strip()
    if not re.fullmatch(r"\d(?:[\d -]*\d)?", raw):
        return False
    digits = re.sub(r"\D", "", raw)
    return (allow_last4 and len(digits) == 4) or 9 <= len(digits) <= 18


def _valid_ifsc(value):
    return bool(value and re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", value))


def invoice_arithmetic(invoice: ExtractedInvoice) -> dict:
    lines = []
    for line in invoice.lines:
        calculated_amount = line.qty * line.unit_price if line.qty is not None and line.unit_price is not None else None
        difference = line.amount - calculated_amount if line.amount is not None and calculated_amount is not None else None
        lines.append({
            "description": line.description,
            "qty": line.qty,
            "unit_price": line.unit_price,
            "extracted_amount": line.amount,
            "calculated_amount": calculated_amount,
            "amount_difference": difference,
            "amount_matches": difference is not None and isclose(difference, 0, abs_tol=1),
        })
    extracted_line_total = sum(line.amount for line in invoice.lines) if all(line.amount is not None for line in invoice.lines) else None
    calculated_line_total = sum(line["calculated_amount"] for line in lines) if all(line["calculated_amount"] is not None for line in lines) else None
    tax_components = (invoice.cgst, invoice.sgst, invoice.igst)
    component_total = sum(tax_components) if all(value is not None for value in tax_components) else None
    tax_total = invoice.total_tax if invoice.total_tax is not None else component_total
    calculated_total = extracted_line_total + tax_total if extracted_line_total is not None and tax_total is not None else None
    taxable_value_difference = extracted_line_total - invoice.taxable_value if extracted_line_total is not None and invoice.taxable_value is not None else None
    tax_component_difference = component_total - invoice.total_tax if component_total is not None and invoice.total_tax is not None else None
    return {
        "lines": lines,
        "extracted_line_total": extracted_line_total,
        "calculated_line_total": calculated_line_total,
        "taxable_value": invoice.taxable_value,
        "taxable_value_difference": taxable_value_difference,
        "taxable_value_matches_lines": taxable_value_difference is not None and isclose(taxable_value_difference, 0, abs_tol=1),
        "cgst": invoice.cgst,
        "sgst": invoice.sgst,
        "igst": invoice.igst,
        "component_tax_total": component_total,
        "extracted_total_tax": invoice.total_tax,
        "tax_component_difference": tax_component_difference,
        "tax_components_match_total": tax_component_difference is not None and isclose(tax_component_difference, 0, abs_tol=1),
        "tax_breakup_present": invoice.tax_breakup_present,
        "invoice_total": invoice.total,
        "calculated_total": calculated_total,
        "total_difference": invoice.total - calculated_total if invoice.total is not None and calculated_total is not None else None,
        "total_matches_calculation": bool(invoice.lines) and invoice.total is not None and calculated_total is not None and isclose(invoice.total, calculated_total, abs_tol=1),
    }


def run_checks(invoice: ExtractedInvoice, vendor: dict | None, po: dict | None, ledger_qty: float = 0, prior_fingerprint: bool = False, policy: Policy | None = None, ledger_lines: list[dict] | None = None, duplicate_match: dict | None = None, arithmetic_result: dict | None = None):
    policy = policy or Policy()
    checks = []
    arithmetic_result = arithmetic_result or invoice_arithmetic(invoice)
    required_fields = {"invoice_number": invoice.invoice_number, "invoice_date": invoice.invoice_date, "vendor_name": invoice.vendor_name, "vendor_gstin": invoice.vendor_gstin, "total": invoice.total}
    missing_fields = [name for name, value in required_fields.items() if value is None or value == ""]
    uncertain_fields = [name for name in required_fields if name not in missing_fields and invoice.field_confidence.get(name, 1) < .7]
    confidence_status = "needs_review" if missing_fields or uncertain_fields else "pass"
    confidence_message = "Critical invoice fields are present and sufficiently confident."
    if missing_fields:
        confidence_message = f"Missing required invoice fields: {', '.join(missing_fields)}. Extraction cannot be completed until these fields are verified."
    elif uncertain_fields:
        confidence_message = f"Low-confidence invoice fields require review: {', '.join(uncertain_fields)}."
    checks.append(_check("EXTRACTION_CONFIDENCE", confidence_status, confidence_message, expected={"required_fields": list(required_fields), "confidence_threshold": .7}, actual={"missing_fields": missing_fields, "uncertain_fields": uncertain_fields}))
    if not invoice.vendor_gstin:
        vendor_status = "needs_review"
        vendor_message = "Vendor matching was not evaluated because the vendor GSTIN is missing. Provide the vendor GSTIN or vendor master identifier."
    else:
        vendor_status = "pass" if vendor else "fail"
        vendor_message = "Vendor matched by GSTIN." if vendor else "Vendor not found in vendor master."
    checks.append(_check("VENDOR_MATCH", vendor_status, vendor_message))
    approved = vendor.get("approved") if vendor else None
    approved = None if approved is None else bool(approved)
    vendor_status = "not_evaluated" if not vendor else ("needs_review" if approved is None else ("pass" if approved else "fail"))
    checks.append(_check("VENDOR_APPROVED", vendor_status, "Vendor is approved." if approved else "Vendor approval was not evaluated because the vendor is missing from vendor master." if not vendor else "Vendor approval is not recorded in vendor master." if approved is None else "Vendor is not approved in vendor master."))
    po_status = "pass" if po else ("needs_review" if not invoice.po_reference else "fail")
    po_message = f"Matched {po['po_number']}." if po else ("PO matching was not evaluated because the invoice has no PO reference. Provide a PO number or supporting procurement evidence." if not invoice.po_reference else "The extracted PO reference did not match a purchase order in the ledger.")
    checks.append(_check("PO_FOUND", po_status, po_message))

    if not po:
        line_status = "not_evaluated"
        line_message = "Line matching was not evaluated because no purchase order is available."
    else:
        line_fail = False
        matched_line_fail = False
        line_warn = False
        tolerance_missing = False
        inclusive_variance = False
        used_lines = set()
        ambiguous = False
        unmatched_invoice_lines = []
        for line_index, line in enumerate(invoice.lines, 1):
            po_index, po_line, score, is_ambiguous, is_unmatched = _match_po_line(line, po["lines"], used_lines)
            if is_unmatched:
                amount = line.amount if line.amount is not None else (line.qty * line.unit_price if line.qty is not None and line.unit_price is not None else None)
                unmatched_invoice_lines.append({
                    "line_no": line_index,
                    "description": line.description or "[description not extracted]",
                    "amount": amount,
                    "similarity": round(score, 4),
                })
                line_fail = True
                continue
            if po_index is not None:
                used_lines.add(po_index)
            if is_ambiguous or line.qty is None or line.unit_price is None or not line.description:
                ambiguous = True
                continue
            variance = abs(line.unit_price - po_line["unit_price"]) / po_line["unit_price"] * 100
            inclusive_price = invoice.tax_inclusive_flag and isclose(line.unit_price, po_line["unit_price"] * 1.18, abs_tol=1)
            if line.qty > po_line["qty"]:
                line_fail = True
                matched_line_fail = True
            elif not inclusive_price and policy.line_price_tolerance_pct is None and variance > 0:
                line_warn = True
                tolerance_missing = True
            elif variance > (policy.line_price_tolerance_pct or 0) and not inclusive_price:
                line_fail = True
                matched_line_fail = True
            elif inclusive_price or variance > 0:
                line_warn = True
                inclusive_variance = inclusive_variance or bool(inclusive_price)
        line_status = "fail" if line_fail else ("needs_review" if line_warn or ambiguous else "pass")
        if unmatched_invoice_lines:
            details = "; ".join(
                f"line {item['line_no']} '{item['description']}' (amount {item['amount']:,.2f})"
                if item["amount"] is not None else
                f"line {item['line_no']} '{item['description']}' (amount not extracted)"
                for item in unmatched_invoice_lines
            )
            line_message = f"Unmatched/extra invoice line(s) do not appear on the PO: {details}."
            if matched_line_fail:
                line_message += " Other matched invoice lines also exceed the configured price or quantity limits."
        else:
            line_message = "One or more invoice lines exceed the configured price tolerance." if line_fail else ("One or more invoice lines could not be confidently mapped to an individual PO line; manual verification is required." if ambiguous else ("A line-price variance was found, but no tolerance is configured; manual approval is required." if tolerance_missing else ("Tax-inclusive line pricing requires review against the tax presentation." if inclusive_variance else (f"Invoice lines match within the configured {policy.line_price_tolerance_pct:g}% price tolerance." if policy.line_price_tolerance_pct is not None else "Invoice lines match the PO exactly."))))
    checks.append(_check(
        "LINE_MATCH",
        line_status,
        line_message,
        expected={"line_price_tolerance_pct": policy.line_price_tolerance_pct, "description_similarity_threshold": LINE_MATCH_SIMILARITY_THRESHOLD} if po else None,
        actual={"unmatched_invoice_lines": unmatched_invoice_lines} if po else None,
        refs=["EV-PO-01"] if line_status in ("fail", "needs_review") else [],
    ))

    missing_arithmetic = []
    if invoice.total is None: missing_arithmetic.append("total")
    if any(line.amount is None for line in invoice.lines): missing_arithmetic.append("line amounts")
    if invoice.total_tax is None and any(value is None for value in (invoice.cgst, invoice.sgst, invoice.igst)): missing_arithmetic.append("tax breakup")
    if missing_arithmetic:
        arithmetic_status = "needs_review"
        arithmetic_message = f"Total arithmetic was not evaluated because extracted data is missing: {', '.join(missing_arithmetic)}."
        arithmetic_expected = {"required": ["line amounts", "CGST", "SGST", "IGST", "total"]}
        arithmetic_actual = {"missing": missing_arithmetic}
    else:
        arithmetic = arithmetic_result["calculated_total"]
        arithmetic_status = "pass" if isclose(arithmetic, invoice.total, abs_tol=1) else "fail"
        arithmetic_message = f"Lines and taxes total ₹{arithmetic:,.2f}; invoice total is ₹{invoice.total:,.2f}."
        arithmetic_expected = {"total": invoice.total}
        arithmetic_actual = {"calculated_total": arithmetic}
    checks.append(_check("TOTAL_ARITHMETIC", arithmetic_status, arithmetic_message, expected=arithmetic_expected, actual=arithmetic_actual))

    cgst = invoice.cgst if invoice.cgst is not None else 0
    sgst = invoice.sgst if invoice.sgst is not None else 0
    igst = invoice.igst if invoice.igst is not None else 0
    supplier_state = _state_code(invoice.vendor_gstin) or (vendor or {}).get("state_code")
    buyer_state = invoice.place_of_supply_state_code or _state_code(invoice.buyer_gstin)
    same_state = supplier_state and buyer_state and supplier_state == buyer_state
    inclusive_total = invoice.taxable_value * 1.18 if invoice.taxable_value is not None else None
    tax_fields = [invoice.cgst, invoice.sgst, invoice.igst]
    tax_components_present = invoice.tax_breakup_present is True or any(value is not None for value in tax_fields) or invoice.total_tax is not None
    tax_values_missing = [name for name, value in (("CGST", invoice.cgst), ("SGST", invoice.sgst), ("IGST", invoice.igst)) if value is None]
    component_total = sum(value for value in (invoice.cgst, invoice.sgst, invoice.igst) if value is not None)
    tax_total = invoice.total_tax if invoice.total_tax is not None else component_total
    tax_breakup_ok = not tax_values_missing and (invoice.total_tax is None or isclose(tax_total, component_total, abs_tol=1))
    if tax_components_present and tax_values_missing:
        gst_status = "needs_review"
        gst_message = f"Tax breakup was indicated, but these components were not extracted: {', '.join(tax_values_missing)}."
    elif tax_components_present and not tax_breakup_ok:
        gst_status = "fail"
        gst_message = "Extracted tax components do not add up to the extracted total tax."
    elif invoice.tax_inclusive_flag and invoice.tax_breakup_present is not True and invoice.total is not None and inclusive_total is not None and (isclose(invoice.total, inclusive_total, abs_tol=1) or isclose(invoice.total, invoice.taxable_value, abs_tol=1)):
        gst_status = "needs_review"
        gst_message = "Tax-inclusive total is plausible, but the invoice does not show a separate tax breakup."
    elif not tax_components_present:
        gst_status = "needs_review"
        gst_message = "Tax fields were not extracted; GST applicability cannot be verified."
    elif same_state and invoice.taxable_value is not None:
        gst_ok = invoice.cgst is not None and invoice.sgst is not None and isclose(invoice.cgst, invoice.taxable_value * .09, abs_tol=1) and isclose(invoice.sgst, invoice.taxable_value * .09, abs_tol=1) and invoice.igst == 0
        gst_status = "pass" if gst_ok else "fail"
        gst_message = "CGST and SGST match the same-state supply." if gst_ok else "Same-state supply requires matching CGST and SGST with no IGST."
    elif supplier_state and buyer_state and invoice.taxable_value is not None:
        gst_ok = invoice.igst is not None and isclose(invoice.igst, invoice.taxable_value * .18, abs_tol=1) and invoice.cgst == 0 and invoice.sgst == 0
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
        prior_by_line = {}
        for index, line in enumerate(ledger_lines or []):
            line_no = _line_number(line, index)
            prior_by_line[line_no] = prior_by_line.get(line_no, 0) + float(line.get("qty", line.get("qty_billed", 0)))
        if ledger_lines is None:
            prior_by_line = {1: float(ledger_qty)}
        used_lines = set()
        current_by_line = {}
        for line in invoice.lines:
            po_index, po_line, _, is_ambiguous, is_unmatched = _match_po_line(line, po["lines"], used_lines)
            if is_unmatched:
                continue
            if po_index is not None:
                used_lines.add(po_index)
            if not is_ambiguous and line.qty is not None and po_line is not None and po_index is not None:
                line_no = _line_number(po_line, po_index)
                current_by_line[line_no] = current_by_line.get(line_no, 0) + line.qty
        cumulative_lines = []
        for po_index, po_line in enumerate(po["lines"]):
            line_no = _line_number(po_line, po_index)
            previous = prior_by_line.get(line_no, 0)
            current = current_by_line.get(line_no, 0)
            cumulative = previous + current
            configured_overrun = policy.cumulative_overrun_tolerance_pct or 0
            limit = po_line["qty"] * (1 + configured_overrun / 100)
            cumulative_lines.append({"line_no": line_no, "description": po_line["description"], "previous": previous, "current": current, "cumulative": cumulative, "ordered": po_line["qty"], "overrun_pct": ((cumulative / po_line["qty"] - 1) * 100) if po_line["qty"] else 0, "within_limit": cumulative <= limit})
        billed = sum(item["cumulative"] for item in cumulative_lines) if cumulative_lines else ledger_qty
        configured_overrun = policy.cumulative_overrun_tolerance_pct or 0
        limit = ordered * (1 + configured_overrun / 100)
        uncertain_mapping = False
        for line in invoice.lines:
            _, _, _, is_ambiguous, is_unmatched = _match_po_line(line, po["lines"])
            if line.qty is None or not line.description or is_ambiguous or is_unmatched:
                uncertain_mapping = True
                break
        tolerance_missing = policy.cumulative_overrun_tolerance_pct is None and any(item["cumulative"] > item["ordered"] for item in cumulative_lines)
        status = "needs_review" if uncertain_mapping or tolerance_missing else ("pass" if cumulative_lines and all(item["within_limit"] for item in cumulative_lines) and billed <= limit else "fail")
        detail = "; ".join(f"line {item['line_no']}: {item['previous']:,.0f} prior + {item['current']:,.0f} current = {item['cumulative']:,.0f}/{item['ordered']:,.0f}" for item in cumulative_lines)
        cumulative_message = f"Cumulative PO billing needs manual line mapping review before it can be approved. {detail}" if uncertain_mapping else (f"Cumulative billing exceeds the PO and no overrun tolerance is configured; manual approval is required. {detail}" if tolerance_missing else (f"{detail} on {po['po_number']} within the configured {policy.cumulative_overrun_tolerance_pct:g}% overrun tolerance." if detail and policy.cumulative_overrun_tolerance_pct is not None else (f"{detail} on {po['po_number']}." if detail else f"No invoice lines could be matched to {po['po_number']}.")))
        checks.append(_check("CUMULATIVE_PO", status, cumulative_message, expected={"po_number": po["po_number"], "ordered": ordered, "overrun_tolerance_pct": policy.cumulative_overrun_tolerance_pct, "lines": cumulative_lines}, actual={"billed": billed}, refs=["EV-01"]))

    match = duplicate_match or ({"match_type": "confirmed", "invoice_number": "prior invoice"} if prior_fingerprint else None)
    match_type = match.get("match_type") if match else None
    duplicate_status = "fail" if match_type == "confirmed" else ("pass" if match_type == "different_vendor" else ("needs_review" if match else "pass"))
    duplicate_message = (
        f"Confirmed duplicate of {match['invoice_number']}." if match_type == "confirmed"
        else f"Potential duplicate; similar prior invoice {match['invoice_number']} requires review." if match_type == "potential"
        else f"Invoice number {match['invoice_number']} is recorded for a different vendor and was not treated as a duplicate." if match_type == "different_vendor"
        else "No duplicate found in the available invoice database; this is not a global duplicate-free guarantee."
    )
    checks.append(_check("DUPLICATE_CHECK", duplicate_status, duplicate_message, expected=match, refs=["EV-DUP-01"] if match else []))

    bank_expected = None
    bank_actual = None
    vendor_account_value = (vendor.get("bank_account_number") or vendor.get("bank_account_last4")) if vendor else None
    invoice_account_value = invoice.bank_account_number or invoice.bank_account_last4
    vendor_account = _normalize_account(vendor_account_value)
    invoice_account = _normalize_account(invoice_account_value)
    vendor_ifsc = _normalize_ifsc(vendor.get("bank_ifsc")) if vendor else None
    invoice_ifsc = _normalize_ifsc(invoice.bank_ifsc)
    bank_expected = {"account_last4": _masked_account(vendor_account), "ifsc": vendor_ifsc} if vendor else None
    bank_actual = {"account_last4": _masked_account(invoice_account), "ifsc": invoice_ifsc} if vendor else None
    if not vendor:
        bank_status = "needs_review"
        bank_message = "Bank details were not verified because the vendor is not in vendor master."
    elif vendor_account and not _valid_account(vendor_account_value, allow_last4=not vendor.get("bank_account_number")):
        bank_status = "fail"
        bank_message = "Vendor master bank account number is invalid."
        bank_actual["invalid_fields"] = ["vendor_account_number"]
    elif vendor_ifsc and not _valid_ifsc(vendor_ifsc):
        bank_status = "fail"
        bank_message = "Vendor master IFSC code is invalid."
        bank_actual["invalid_fields"] = ["vendor_ifsc"]
    elif not vendor_account or not vendor_ifsc:
        bank_status = "needs_review"
        bank_message = "Bank details were not verified because vendor master bank information is incomplete."
    elif invoice_account and not _valid_account(invoice_account_value, allow_last4=not invoice.bank_account_number):
        bank_status = "fail"
        bank_message = "Invoice bank account number is invalid and could not be matched to vendor master."
        bank_actual["invalid_fields"] = ["invoice_account_number"]
    elif invoice_ifsc and not _valid_ifsc(invoice_ifsc):
        bank_status = "fail"
        bank_message = "Invoice IFSC code is invalid and could not be matched to vendor master."
        bank_actual["invalid_fields"] = ["invoice_ifsc"]
    elif not invoice_account or not invoice_ifsc:
        bank_status = "needs_review"
        bank_message = "Bank details were not verified because the invoice is missing account or IFSC data."
    else:
        master_full = _normalize_account(vendor.get("bank_account_number"))
        invoice_full = _normalize_account(invoice.bank_account_number)
        account_match = invoice_full == master_full if invoice_full and master_full else invoice_account[-4:] == vendor_account[-4:]
        ifsc_match = invoice_ifsc == vendor_ifsc
        bank_status = "pass" if account_match and ifsc_match else "fail"
        mismatches = []
        mismatch_fields = []
        if not account_match: mismatch_fields.append("account"); mismatches.append(f"account {_masked_account(invoice_account)} vs vendor master {_masked_account(vendor_account)}")
        if not ifsc_match: mismatch_fields.append("ifsc"); mismatches.append(f"IFSC {invoice_ifsc or '[missing]'} vs vendor master {vendor_ifsc or '[missing]'}")
        bank_message = "Bank details match vendor master." if bank_status == "pass" else "Bank details differ from vendor master: " + "; ".join(mismatches) + "."
        bank_actual["mismatch_fields"] = mismatch_fields
    checks.append(_check("BANK_DETAILS", bank_status, bank_message, expected=bank_expected, actual=bank_actual, refs=["EV-BANK-01"] if vendor else []))
    return checks
