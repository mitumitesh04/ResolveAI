"""Evidence retrieval and synthesis for deterministic invoice exceptions."""
import json
import sqlite3
import urllib.parse
import urllib.request

from app.config import settings
from app.extraction import ExtractionError, _gemini_json, _groq_json, _http_json, _retry as retry_provider
from app.pipeline.validator import validate


SOURCE_BY_CHECK = {
    "EXTRACTION_CONFIDENCE": "validation",
    "VENDOR_MATCH": "vendor",
    "VENDOR_APPROVED": "vendor",
    "BANK_DETAILS": "vendor",
    "PO_FOUND": "po",
    "LINE_MATCH": "po",
    "CUMULATIVE_PO": "po",
    "TOTAL_ARITHMETIC": "arithmetic",
    "GST_CHECK": "arithmetic",
    "DUPLICATE_CHECK": "history",
}

SOURCES = {
    "validation": {
        "title": "Review extracted invoice fields",
        "question": "Which required or low-confidence extracted fields need verification?",
        "source": "Deterministic validation",
        "tool": None,
    },
    "vendor": {
        "title": "Verify vendor approval and bank details",
        "question": "Does vendor master verify the invoice vendor, approval and bank details?",
        "source": "Vendor master",
        "tool": "get_vendor_master",
    },
    "po": {
        "title": "Compare invoice lines with the purchase order",
        "question": "How do the invoice PO, line descriptions, quantities, prices and cumulative quantities compare?",
        "source": "Purchase-order record",
        "tool": "get_po_record",
    },
    "arithmetic": {
        "title": "Reconcile invoice amounts and taxes",
        "question": "Do extracted line extensions, taxable value, tax components and invoice total reconcile?",
        "source": "Extracted invoice arithmetic",
        "tool": "calculate_invoice_arithmetic",
    },
    "history": {
        "title": "Check invoice history for duplicates",
        "question": "Does completed invoice history contain a same-vendor invoice match?",
        "source": "Completed invoice history",
        "tool": "search_invoice_history",
    },
}


class InvestigationUnavailable(RuntimeError):
    pass


def _prompt(content):
    return f"""Explain the evidence already retrieved for these deterministic invoice exceptions.
Do not choose additional queries, repeat validation, modify invoice values, make a policy decision,
or claim evidence that is not present. For each step, distinguish an established finding from an
unresolved question and cite only the supplied evidence id. Keep findings and the explanation
concise. Return JSON only:
{{"findings":[{{"step_index":0,"finding":"...","uncertainty":"...","impact":"...",
"resolved":false,"evidence_refs":["EV-INV-01"]}}],
"explanation":"short evidence-grounded summary","root_cause":"NEEDS_REVIEW",
"confidence":0.0,"question_for_reviewer":null}}
Checks and invoice fields: {json.dumps(content["checks"], ensure_ascii=False)}
Executed source results: {json.dumps(content["tool_results"], ensure_ascii=False)}
"""


def _request_provider(provider, prompt):
    if provider == "gemini":
        model = urllib.parse.quote(settings.gemini_model, safe="")
        key = urllib.parse.quote(settings.gemini_api_key or "", safe="")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
        return _gemini_json(_http_json(request, provider))
    url = "https://api.groq.com/openai/v1/chat/completions"
    body = {"model": settings.groq_model, "temperature": 0, "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "Explain supplied invoice evidence only. Do not query or decide policy. Return JSON only."}, {"role": "user", "content": prompt}]}
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.groq_api_key}"}, method="POST")
    return _groq_json(_http_json(request, provider))


def _configured_model_call(content, emit):
    prompt = _prompt(content)
    providers = []
    if settings.gemini_api_key:
        providers.append("gemini")
    if settings.groq_api_key:
        providers.append("groq")
    if not providers:
        raise InvestigationUnavailable("No investigation LLM provider is configured.")
    errors = []
    for provider in providers:
        attempt = 0

        def request_with_trace():
            nonlocal attempt
            attempt += 1
            emit("llm_call", {"provider": provider, "phase": "synthesis", "attempt": attempt, "input": content})
            try:
                return _request_provider(provider, prompt)
            except ExtractionError as error:
                detail = str(error).replace("extraction", "investigation")
                emit("llm_result", {"provider": provider, "phase": "synthesis", "attempt": attempt, "outcome": "failed", "error": detail})
                raise

        try:
            result = retry_provider(provider, request_with_trace)
        except ExtractionError as error:
            detail = str(error).replace("extraction", "investigation")
            errors.append(f"{provider}: {detail}")
            continue
        if not isinstance(result, dict):
            errors.append(f"{provider}: response was not a JSON object")
            emit("llm_result", {"provider": provider, "phase": "synthesis", "attempt": attempt, "outcome": "failed", "error": errors[-1]})
            continue
        emit("llm_result", {"provider": provider, "phase": "synthesis", "attempt": attempt, "outcome": "completed", "result": result})
        return {"provider": provider, "result": result}
    raise InvestigationUnavailable("; ".join(errors) or "All configured investigation providers failed.")


def _check_data(check):
    return check.model_dump(mode="json") if hasattr(check, "model_dump") else dict(check)


def _tool_input(tool_name, invoice):
    if tool_name == "get_vendor_master":
        return {"vendor_gstin": invoice.vendor_gstin}
    if tool_name == "get_po_record":
        return {"po_number": invoice.po_reference}
    if tool_name == "search_invoice_history":
        return {"vendor_gstin": invoice.vendor_gstin, "invoice_number": invoice.invoice_number}
    return {}


def _outcome(result):
    if result is None:
        return "not_found"
    if isinstance(result, dict) and result.get("queried") is False:
        return "not_queried"
    if isinstance(result, dict) and result.get("found") is False:
        return "not_found"
    return "completed"


def _check_status(check):
    return check.get("status")


def _issue_established(checks, result):
    vendor = result.get("vendor") if isinstance(result, dict) else None
    record = result.get("record") if isinstance(result, dict) else None
    matches = result.get("matches") if isinstance(result, dict) else None
    arithmetic_present = isinstance(result, dict) and any(
        key in result for key in ("calculated_total", "taxable_value", "component_tax_total", "total_matches_calculation")
    )
    for check in checks:
        code = check.get("code")
        if check.get("status") == "fail":
            if code in ("VENDOR_APPROVED", "BANK_DETAILS") and vendor:
                return True
            if code in ("PO_FOUND", "LINE_MATCH", "CUMULATIVE_PO") and record:
                return True
            if code in ("TOTAL_ARITHMETIC", "GST_CHECK") and arithmetic_present:
                return True
            if code == "DUPLICATE_CHECK" and matches:
                return True
        if check.get("status") != "needs_review":
            continue
        if code == "VENDOR_APPROVED" and vendor and vendor.get("approved") is not True:
            return True
        if code == "BANK_DETAILS" and vendor:
            if not (vendor.get("bank_account_number") or vendor.get("bank_account_last4")) or not vendor.get("bank_ifsc"):
                return True
        if code == "CUMULATIVE_PO":
            expected = check.get("expected") or {}
            if any(line.get("within_limit") is False for line in expected.get("lines", [])):
                return True
            if "no overrun tolerance" in check.get("message", "").lower():
                return True
        if code == "EXTRACTION_CONFIDENCE":
            actual = check.get("actual") or {}
            if actual.get("missing_fields") or actual.get("uncertain_fields"):
                return True
    return False


def _step_status(step, checks, result, resolved):
    if step["outcome"] == "failed":
        return "investigation_unavailable"
    if step["outcome"] == "not_queried":
        return "unresolved"
    if step["outcome"] == "not_found":
        return "no_records_found"
    if not step.get("evidence_id"):
        return "unresolved"
    if _issue_established(checks, result):
        return "issue_identified"
    if not resolved:
        return "partially_verified"
    if any(check.get("status") == "needs_review" for check in checks):
        return "partially_verified"
    return "evidence_retrieved"


def _vendor_finding(result, checks):
    vendor = result.get("vendor") if isinstance(result, dict) else None
    if not isinstance(vendor, dict) or result.get("found") is False:
        return None

    checks_by_code = {check.get("code"): check for check in checks}
    match_status = (checks_by_code.get("VENDOR_MATCH") or {}).get("status")
    approval_status = (checks_by_code.get("VENDOR_APPROVED") or {}).get("status")
    bank_status = (checks_by_code.get("BANK_DETAILS") or {}).get("status")
    approved = vendor.get("approved")
    has_account = bool(vendor.get("bank_account_number") or vendor.get("bank_account_last4"))
    has_ifsc = bool(vendor.get("bank_ifsc"))

    finding_parts = ["Vendor record exists."]
    if match_status == "pass":
        finding_parts.append("GSTIN matches the invoice.")
    elif match_status == "fail":
        finding_parts.append("GSTIN does not match the invoice.")

    if approved is None:
        finding_parts.append("Approval is not recorded.")
    elif bool(approved):
        finding_parts.append("Approval is recorded.")
    else:
        finding_parts.append("The vendor is marked not approved.")

    missing_bank_fields = []
    if not has_account:
        missing_bank_fields.append("bank account")
    if not has_ifsc:
        missing_bank_fields.append("IFSC")
    if missing_bank_fields:
        finding_parts.append(f"{' and '.join(missing_bank_fields)} {'is' if len(missing_bank_fields) == 1 else 'are'} unavailable in vendor master.")
    elif bank_status == "pass":
        finding_parts.append("Invoice bank details match vendor master.")
    elif bank_status == "fail":
        finding_parts.append("Invoice bank details do not match vendor master.")
    else:
        finding_parts.append("Bank account and IFSC are recorded in vendor master.")

    uncertainty_parts = []
    if approved is None:
        uncertainty_parts.append("Approval eligibility cannot be confirmed because the master record has no approval value.")
    if missing_bank_fields:
        uncertainty_parts.append(
            f"Payment details cannot be verified against the vendor master without {' and '.join(missing_bank_fields)}."
        )
    elif bank_status == "needs_review":
        uncertainty_parts.append("Invoice bank details are incomplete, so they cannot be compared with the vendor master.")

    impact_parts = []
    if approval_status == "fail":
        impact_parts.append("The vendor is not approved, so payment must not proceed under the configured controls.")
    elif approval_status == "needs_review":
        impact_parts.append("Payment eligibility cannot be confirmed until vendor approval is verified.")
    if bank_status == "fail":
        impact_parts.append("Resolve the bank-detail mismatch before releasing payment.")
    elif bank_status == "needs_review":
        impact_parts.append("Payment eligibility cannot be confirmed until bank details are verified.")
    if not impact_parts:
        impact_parts.append("Vendor controls are verified; remaining invoice exceptions and configured policy determine the next action.")

    return {
        "finding": " ".join(finding_parts),
        "uncertainty": " ".join(uncertainty_parts),
        "impact": " ".join(impact_parts),
    }


def _unavailable(message, provider, evidence, steps):
    for step in steps:
        step.update({
            "status": "investigation_unavailable",
            "finding": "Evidence was retrieved, but the investigation summary could not be completed." if step.get("evidence_id") else "No verified finding is available.",
            "uncertainty": message,
            "impact": "The deterministic checks and policy decision remain authoritative.",
            "resolved": False,
            "evidence_refs": [step["evidence_id"]] if step.get("evidence_id") else [],
        })
    return {
        "status": "unavailable",
        "provider": provider,
        "evidence": evidence,
        "steps": steps,
        "conclusion": {
            "root_cause": "INVESTIGATION_UNAVAILABLE",
            "confidence": 0,
            "explanation": "Investigation could not be completed; retrieved evidence is preserved but not interpreted.",
            "evidence": [{"evidence_id": step["evidence_id"]} for step in steps if step.get("evidence_id")],
            "recommended_action": "HOLD_FOR_REVIEW",
            "question_for_reviewer": message,
            "validated": False,
            "uncertainty": message,
            "findings": steps,
        },
        "error": message,
    }


def investigate_exceptions(checks, invoice, tools, emit, model_call=None):
    """Fetch one cached source per exception group, then synthesize its evidence once."""
    model_call = model_call or _configured_model_call
    all_checks = [_check_data(check) for check in checks]
    exceptions = [
        check for check in all_checks
        if check.get("status") in ("fail", "needs_review")
    ]
    if not exceptions:
        return {"status": "not_needed", "provider": None, "evidence": [], "steps": [], "conclusion": None}

    grouped = {}
    for check in exceptions:
        source_key = SOURCE_BY_CHECK.get(check["code"], "validation")
        grouped.setdefault(source_key, []).append(check)

    evidence = []
    tool_results = []
    steps = []
    for source_key, related_checks in grouped.items():
        source = SOURCES[source_key]
        tool_name = source["tool"]
        question = source["question"]
        check_codes = [check["code"] for check in related_checks]
        arguments = _tool_input(tool_name, invoice) if tool_name else {}
        step_index = len(steps)
        result = None
        evidence_id = None
        if tool_name is None:
            result = {"status": related_checks[0]["status"], "message": related_checks[0]["message"], "expected": related_checks[0].get("expected"), "actual": related_checks[0].get("actual")}
            evidence_id = f"EV-INV-{len(evidence) + 1:02d}"
            evidence.append({"evidence_id": evidence_id, "source": source["source"], "tool": None, "input": arguments, "data": result})
            outcome = "completed"
        else:
            tool = tools.get(tool_name)
            if not isinstance(tool, dict) or not callable(tool.get("handler")):
                outcome = "failed"
                error = f"Tool {tool_name} is unavailable."
                emit("tool_unavailable", {"step_index": step_index, "tool": tool_name, "source": source["source"], "input": arguments, "error": error, "check_codes": check_codes})
                result = {"error": error}
            else:
                emit("agent_step", {"kind": "tool_call", "step_index": step_index, "question": question, "tool": tool_name, "source": tool.get("source", source["source"]), "input": arguments, "reused": bool(tool.get("reused")), "check_codes": check_codes})
                try:
                    result = tool["handler"](arguments)
                    outcome = _outcome(result)
                    evidence_id = f"EV-INV-{len(evidence) + 1:02d}"
                    evidence.append({"evidence_id": evidence_id, "source": tool.get("source", source["source"]), "tool": tool_name, "input": arguments, "reused": bool(tool.get("reused")), "data": result})
                    emit("agent_step", {"kind": "tool_result", "step_index": step_index, "question": question, "tool": tool_name, "source": tool.get("source", source["source"]), "input": arguments, "reused": bool(tool.get("reused")), "outcome": outcome, "evidence_id": evidence_id, "result": result})
                except (KeyError, TypeError, ValueError, OSError, sqlite3.Error, ExtractionError) as error:
                    outcome = "failed"
                    result = {"error": str(error)}
                    emit("agent_step", {"kind": "tool_result", "step_index": step_index, "question": question, "tool": tool_name, "source": tool.get("source", source["source"]), "input": arguments, "outcome": outcome, "error": str(error)})
        if tool_name is None:
            tool_results.append({"step_index": step_index, "question": question, "tool": None, "source": source["source"], "input": arguments, "outcome": outcome, "evidence_id": evidence_id, "result": result})
        elif outcome == "failed":
            tool_results.append({"step_index": step_index, "question": question, "tool": tool_name, "source": source["source"], "input": arguments, "outcome": outcome, "error": result.get("error")})
        else:
            tool_results.append({"step_index": step_index, "question": question, "tool": tool_name, "source": source["source"], "input": arguments, "outcome": outcome, "evidence_id": evidence_id, "result": result})
        step = {
            "step_index": step_index,
            "title": source["title"],
            "question": question,
            "tool": tool_name,
            "source": source["source"],
            "input": arguments,
            "outcome": outcome,
            "evidence_id": evidence_id,
            "check_codes": check_codes,
        }
        if outcome == "failed":
            step["error"] = result.get("error")
        steps.append(step)
        if tool_name is None:
            step["result"] = result

    try:
        synthesis_response = model_call({"checks": exceptions, "invoice": {
            "invoice_number": invoice.invoice_number,
            "vendor_gstin": invoice.vendor_gstin,
            "po_reference": invoice.po_reference,
            "lines": [line.model_dump(mode="json") for line in invoice.lines],
            "taxable_value": invoice.taxable_value,
            "cgst": invoice.cgst,
            "sgst": invoice.sgst,
            "igst": invoice.igst,
            "total_tax": invoice.total_tax,
            "total": invoice.total,
        }, "tool_results": tool_results}, emit)
        provider = synthesis_response["provider"]
        synthesis = synthesis_response["result"]
        if not isinstance(synthesis, dict):
            raise InvestigationUnavailable("The investigation model returned an invalid response.")
        model_findings = synthesis.get("findings", [])
        if not isinstance(model_findings, list):
            raise InvestigationUnavailable("The investigation model returned invalid findings.")
    except (InvestigationUnavailable, KeyError, TypeError, ValueError) as error:
        message = str(error) or "The investigation findings could not be generated."
        emit("investigation_unavailable", {"reason": message})
        result = _unavailable(message, locals().get("provider"), evidence, steps)
        for step in steps:
            emit("investigation_step", step)
        return result

    findings_by_step = {item.get("step_index"): item for item in model_findings if isinstance(item, dict)}
    for step in steps:
        related_checks = [check for check in exceptions if check["code"] in step["check_codes"]]
        finding = findings_by_step.get(step["step_index"], {})
        result_item = next((item for item in tool_results if item["step_index"] == step["step_index"]), {})
        result = result_item.get("result") or {}
        cited_refs = finding.get("evidence_refs", []) if isinstance(finding.get("evidence_refs", []), list) else []
        cited_refs = [ref for ref in cited_refs if ref == step.get("evidence_id")]
        resolved = bool(finding.get("resolved")) and bool(cited_refs) and step["outcome"] == "completed"
        finding_text = str(finding.get("finding") or "The retrieved result was not interpreted.")
        uncertainty = str(finding.get("uncertainty") or "The available evidence does not establish this question.")
        impact = str(finding.get("impact") or "Use deterministic validation and policy for the next action.")
        if step["outcome"] == "failed":
            finding_text = str(result_item.get("error") or "The source query did not complete.")
            uncertainty = "No source evidence is available because the query failed."
            impact = "Do not treat this exception as investigated; deterministic validation and policy remain authoritative."
            cited_refs = []
            resolved = False
        elif step["outcome"] == "not_queried":
            finding_text = str(result.get("reason") or "No source lookup was run.")
            uncertainty = "The source could not be queried with the available invoice identifiers."
            impact = "The exception remains unresolved; use deterministic validation and policy."
            cited_refs = [step["evidence_id"]] if step.get("evidence_id") else []
            resolved = False
        elif step["outcome"] == "not_found":
            finding_text = f"No matching record was returned by {step['source']}."
            uncertainty = "This result is limited to the searched source and does not prove that no supporting record exists elsewhere."
            impact = "Keep the exception subject to the configured policy and any required manual review."
            cited_refs = [step["evidence_id"]] if step.get("evidence_id") else []
            resolved = False
        elif step["tool"] == "get_vendor_master":
            vendor_summary = _vendor_finding(result, all_checks)
            if vendor_summary:
                finding_text = vendor_summary["finding"]
                uncertainty = vendor_summary["uncertainty"]
                impact = vendor_summary["impact"]
                cited_refs = [step["evidence_id"]] if step.get("evidence_id") else []
        step.update({
            "finding": finding_text,
            "uncertainty": uncertainty,
            "impact": impact,
            "resolved": resolved,
            "evidence_refs": cited_refs,
            "status": _step_status(step, related_checks, result, resolved),
        })
        emit("investigation_step", step)

    citations = [{"evidence_id": ref} for step in steps for ref in step["evidence_refs"]]
    explanation = str(synthesis.get("explanation") or "The available evidence does not resolve every exception.")
    candidate_root = str(synthesis.get("root_cause") or "NEEDS_REVIEW")
    arithmetic_evidence = next((item["data"] for item in evidence if item["tool"] == "calculate_invoice_arithmetic"), None)
    verified_tax_inclusive = (
        candidate_root == "TAX_INCLUSIVE_PRESENTATION"
        and invoice.tax_inclusive_flag is True
        and invoice.tax_breakup_present is not True
        and arithmetic_evidence is not None
        and arithmetic_evidence.get("total_matches_calculation") is True
    )
    try:
        confidence = max(0, min(1, float(synthesis.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0
    conclusion = {
        "root_cause": "TAX_INCLUSIVE_PRESENTATION" if verified_tax_inclusive else "NEEDS_REVIEW",
        "confidence": confidence if verified_tax_inclusive else 0,
        "explanation": explanation,
        "evidence": citations,
        "recommended_action": "HOLD_FOR_REVIEW",
        "question_for_reviewer": synthesis.get("question_for_reviewer"),
        "validated": False,
        "findings": steps,
    }
    citation_validation = validate(conclusion, evidence)
    conclusion["validated"] = citation_validation["passed"] and bool(steps) and all(step["resolved"] for step in steps)
    emit("validation_result", citation_validation)
    return {
        "status": "completed",
        "provider": provider,
        "evidence": evidence,
        "steps": steps,
        "conclusion": conclusion,
    }
