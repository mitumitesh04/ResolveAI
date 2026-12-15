"""Deterministic investigation used when an LLM is unavailable or disabled."""
def investigate(checks, invoice, po, ledger_qty=0, prior_fingerprint=False, ledger_lines=None, duplicate_match=None):
    codes={c.code:c for c in checks}
    match = duplicate_match or ({"match_type": "confirmed", "invoice_number": "prior invoice"} if prior_fingerprint else None)
    evidence = []
    if match:
        root="DUPLICATE_RESUBMISSION"
        confidence = .95 if match.get("match_type") == "confirmed" else .7
        qualifier = "confirmed duplicate" if match.get("match_type") == "confirmed" else "potential duplicate"
        explanation=f"This invoice is a {qualifier} of prior invoice {match.get('invoice_number', 'an earlier invoice')} based on the available invoice history."
        evidence = [{"evidence_id":"EV-DUP-01", "field_path":"matched_invoice", "value":match.get("invoice_number")}]
    elif codes.get("EXTRACTION_CONFIDENCE") and codes["EXTRACTION_CONFIDENCE"].status=="needs_review":
        root="EXTRACTION_INCOMPLETE"; confidence=.95; explanation=codes["EXTRACTION_CONFIDENCE"].message
    elif codes.get("BANK_DETAILS") and codes["BANK_DETAILS"].status=="fail":
        root="BANK_DETAILS_MISMATCH"; confidence=.95; explanation=codes["BANK_DETAILS"].message
        evidence = [{"evidence_id":"EV-BANK-01", "field_path":"bank_details", "value":codes["BANK_DETAILS"].actual}]
    elif invoice.tax_inclusive_flag is True and invoice.tax_breakup_present is not True:
        root="TAX_INCLUSIVE_PRESENTATION"; confidence=.95; explanation="The invoice is marked tax-inclusive and no separate tax breakup was extracted."
    elif codes.get("CUMULATIVE_PO") and codes["CUMULATIVE_PO"].status=="fail":
        root="CUMULATIVE_OVERBILLING"; confidence=.95; explanation=codes["CUMULATIVE_PO"].message
        evidence = [{"evidence_id":"EV-01", "field_path":"data.lines", "value":codes["CUMULATIVE_PO"].actual}]
    elif codes.get("CUMULATIVE_PO") and codes["CUMULATIVE_PO"].status=="needs_review":
        root="CUMULATIVE_POLICY_REVIEW"; confidence=.95; explanation=codes["CUMULATIVE_PO"].message
        evidence = [{"evidence_id":"EV-01", "field_path":"data.lines", "value":codes["CUMULATIVE_PO"].actual}]
    elif codes.get("LINE_MATCH") and codes["LINE_MATCH"].status=="needs_review":
        root="LINE_MAPPING_NEEDS_REVIEW"; confidence=.95; explanation=codes["LINE_MATCH"].message
        evidence = [{"evidence_id":"EV-PO-01", "field_path":"po_line_mapping", "value":codes["LINE_MATCH"].expected}]
    else: root="UNEXPLAINED"; confidence=.7; explanation="The deterministic checks found an exception that needs review."
    return {"root_cause":root,"confidence":confidence,"explanation":explanation,"evidence":evidence,"recommended_action":"HOLD_FOR_REVIEW","question_for_reviewer":None,"validated":True}
