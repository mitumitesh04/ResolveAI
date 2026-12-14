"""Citation validator for investigator conclusions."""
import re
def validate(conclusion, evidence):
    by={x["evidence_id"]:x for x in evidence}; notes=[]
    for cite in conclusion.get("evidence",[]):
        if cite.get("evidence_id") not in by: notes.append("missing evidence id")
    nums=re.findall(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?", conclusion.get("explanation", ""))
    available=str(evidence)
    if any(n.replace(",","") not in available.replace(",","") for n in nums): notes.append("explanation contains an uncited number")
    return {"passed":not notes,"notes":notes}
