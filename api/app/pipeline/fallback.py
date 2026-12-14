"""Deterministic investigation used when an LLM is unavailable or disabled."""
def investigate(checks, invoice, po, ledger_qty=0, prior_fingerprint=False):
    codes={c.code:c for c in checks}
    if prior_fingerprint: root="DUPLICATE_RESUBMISSION"; explanation="The invoice fingerprint matches an earlier invoice with the same commercial lines."
    elif codes.get("CUMULATIVE_PO") and codes["CUMULATIVE_PO"].status=="fail": root="CUMULATIVE_OVERBILLING"; explanation=codes["CUMULATIVE_PO"].message
    elif invoice.tax_inclusive_flag is True and invoice.tax_breakup_present is not True: root="TAX_INCLUSIVE_PRESENTATION"; explanation="The invoice is marked tax-inclusive and no separate tax breakup was extracted."
    else: root="UNEXPLAINED"; explanation="The deterministic checks found an exception that needs review."
    return {"root_cause":root,"confidence":.95,"explanation":explanation,"evidence":[],"recommended_action":"HOLD_FOR_REVIEW","question_for_reviewer":None,"validated":True}
