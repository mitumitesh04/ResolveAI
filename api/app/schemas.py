from datetime import date
from pydantic import BaseModel, Field

class Line(BaseModel):
    description: str | None = None
    qty: float | None = None
    unit_price: float | None = None
    amount: float | None = None
    uom: str = "units"

class ExtractedInvoice(BaseModel):
    vendor_name: str | None = None
    vendor_gstin: str | None = None
    buyer_gstin: str = "29AAKCB4821M1Z6"
    place_of_supply_state_code: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    po_reference: str | None = None
    lines: list[Line] = Field(default_factory=list)
    taxable_value: float | None = None
    cgst: float | None = None
    sgst: float | None = None
    igst: float | None = None
    total_tax: float | None = None
    tax_breakup_present: bool | None = None
    tax_inclusive_flag: bool | None = None
    total: float | None = None
    bank_account_last4: str | None = None
    bank_account_number: str | None = None
    bank_ifsc: str | None = None
    field_confidence: dict[str, float] = Field(default_factory=dict)

class CheckResult(BaseModel):
    code: str
    status: str
    message: str
    expected: object | None = None
    actual: object | None = None
    evidence_refs: list[str] = Field(default_factory=list)

class Conclusion(BaseModel):
    root_cause: str
    confidence: float
    explanation: str
    evidence: list[dict]
    recommended_action: str
    question_for_reviewer: str | None = None
    validated: bool = True

class Policy(BaseModel):
    line_price_tolerance_pct: float | None = None
    cumulative_overrun_tolerance_pct: float | None = None
    accept_tax_inclusive_reconciliation: bool = True

