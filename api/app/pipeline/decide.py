"""Single deterministic policy engine for the final invoice verdict."""
from app.schemas import Policy


def _tax_inclusive_policy_eligible(extraction, checks, policy):
    if not policy.accept_tax_inclusive_reconciliation or not extraction.get("tax_inclusive_flag") or extraction.get("tax_breakup_present") is True:
        return False
    by = {check.get("code") if isinstance(check, dict) else check.code: check for check in checks}
    arithmetic = by.get("TOTAL_ARITHMETIC")
    gst = by.get("GST_CHECK")
    if not arithmetic or not gst:
        return False
    arithmetic_status = arithmetic.get("status") if isinstance(arithmetic, dict) else arithmetic.status
    gst_status = gst.get("status") if isinstance(gst, dict) else gst.status
    if arithmetic_status != "pass" or gst_status != "needs_review":
        return False
    for check in checks:
        status = check.get("status") if isinstance(check, dict) else check.status
        if status == "fail":
            return False
        if status != "needs_review":
            continue
        code = check.get("code") if isinstance(check, dict) else check.code
        message = check.get("message", "") if isinstance(check, dict) else check.message
        if code == "GST_CHECK":
            continue
        if code == "LINE_MATCH" and "tax-inclusive line pricing requires review" in message.lower():
            continue
        return False
    return True


def decide(extraction, checks, conclusion, policy: Policy | None = None):
    policy = policy or Policy()
    by = {check["code"] if isinstance(check, dict) else check.code: check for check in checks}

    def status(code):
        check = by.get(code)
        return check.get("status") if isinstance(check, dict) else (check.status if check else None)

    def message(check):
        return check.get("message") if isinstance(check, dict) else check.message

    reasons = [message(check) for check in checks if (check.get("status") if isinstance(check, dict) else check.status) not in ("pass", "not_applicable", "not_evaluated")]

    def result(verdict, rule, root_cause):
        evidence_refs = {
            "BANK_DETAILS_MISMATCH": ["EV-BANK-01"],
            "DUPLICATE_INVOICE": ["EV-DUP-01"],
            "CUMULATIVE_OVERBILLING": ["EV-01"],
            "LINE_MAPPING_NEEDS_REVIEW": ["EV-PO-01"],
            "CUMULATIVE_POLICY_REVIEW": ["EV-01"],
            "TAX_INCLUSIVE_PRESENTATION": ["EV-TAX-01"],
            "GST_MISMATCH": ["EV-TAX-01"],
        }.get(root_cause, [])
        rule_check = {"R1_BANK_MISMATCH": "BANK_DETAILS", "R2_EXACT_DUPLICATE": "DUPLICATE_CHECK", "R4_INVALID_ARITHMETIC": "TOTAL_ARITHMETIC", "R5_VENDOR_NOT_APPROVED": "VENDOR_APPROVED", "R6_VENDOR_NOT_FOUND": "VENDOR_MATCH", "R7_EXTRACTION_INCOMPLETE": "EXTRACTION_CONFIDENCE", "R8_MISSING_PO": "PO_FOUND", "R9_CUMULATIVE_OVERRUN": "CUMULATIVE_PO", "R12_LINE_MISMATCH": "LINE_MATCH", "R13_GST_MISMATCH": "GST_CHECK", "R14_PRICE_WITHIN_TOLERANCE": "LINE_MATCH"}.get(rule)
        primary_check = by.get(rule_check) if rule_check else None
        primary_reason = message(primary_check) if primary_check else (reasons[0] if reasons else "All evaluated checks passed.")
        secondary_reasons = [reason for reason in reasons if reason != primary_reason]
        return {"verdict": verdict, "deciding_rule": rule, "root_cause": root_cause, "primary_reason": primary_reason, "secondary_reasons": secondary_reasons, "reasons": reasons, "evidence_refs": evidence_refs}

    # Rule order is deliberate: the first matching rule is the only decision reason.
    if status("BANK_DETAILS") == "fail":
        return result("HOLD", "R1_BANK_MISMATCH", "BANK_DETAILS_MISMATCH")
    if status("DUPLICATE_CHECK") == "fail":
        return result("REJECT", "R2_EXACT_DUPLICATE", "DUPLICATE_INVOICE")
    if status("EXTRACTION_CONFIDENCE") == "needs_review":
        return result("HOLD", "R7_EXTRACTION_INCOMPLETE", "EXTRACTION_INCOMPLETE")
    if status("TOTAL_ARITHMETIC") == "fail":
        return result("HOLD", "R4_INVALID_ARITHMETIC", "INVALID_ARITHMETIC")
    if status("VENDOR_APPROVED") == "fail":
        return result("REJECT", "R5_VENDOR_NOT_APPROVED", "VENDOR_NOT_APPROVED")
    if status("VENDOR_MATCH") == "fail":
        return result("HOLD", "R6_VENDOR_NOT_FOUND", "VENDOR_NOT_FOUND")
    if status("EXTRACTION_CONFIDENCE") == "fail":
        return result("HOLD", "R7_EXTRACTION_INCOMPLETE", "EXTRACTION_INCOMPLETE")
    if status("PO_FOUND") in ("fail", "needs_review"):
        return result("HOLD", "R8_MISSING_PO", "PO_MISSING")
    if status("CUMULATIVE_PO") in ("fail", "needs_review"):
        return result("HOLD", "R9_CUMULATIVE_OVERRUN", "CUMULATIVE_OVERBILLING" if status("CUMULATIVE_PO") == "fail" else "CUMULATIVE_POLICY_REVIEW")
    if all((check.get("status") if isinstance(check, dict) else check.status) in ("pass", "not_applicable", "not_evaluated") for check in checks):
        return result("APPROVE", "R10_ALL_PASS", "ALL_CHECKS_PASSED")
    if _tax_inclusive_policy_eligible(extraction, checks, policy):
        return result("APPROVE_WITH_NOTE", "R11_TAX_PRESENTATION", "TAX_INCLUSIVE_PRESENTATION")
    if status("LINE_MATCH") == "fail":
        return result("HOLD", "R12_LINE_MISMATCH", "LINE_MISMATCH")
    if status("GST_CHECK") == "fail":
        return result("HOLD", "R13_GST_MISMATCH", "GST_MISMATCH")
    line_message = message(by["LINE_MATCH"]) if by.get("LINE_MATCH") else ""
    if status("LINE_MATCH") == "needs_review" and "manual" not in line_message.lower() and not extraction.get("tax_inclusive_flag") and all((check.get("status") if isinstance(check, dict) else check.status) in ("pass", "needs_review", "not_applicable", "not_evaluated") for check in checks if (check.get("code") if isinstance(check, dict) else check.code) != "LINE_MATCH"):
        return result("APPROVE_WITH_NOTE", "R14_PRICE_WITHIN_TOLERANCE", "PRICE_WITHIN_TOLERANCE")
    if status("LINE_MATCH") == "needs_review":
        return result("HOLD", "R12_LINE_MISMATCH", "LINE_MAPPING_NEEDS_REVIEW")
    return result("HOLD", "R15_NEEDS_REVIEW", "NEEDS_REVIEW")
