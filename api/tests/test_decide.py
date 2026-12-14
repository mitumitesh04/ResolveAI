from app.data import samples,VENDORS,po_for
from app.pipeline.rules import run_checks
from app.pipeline.fallback import investigate
from app.pipeline.decide import decide
from app.schemas import Policy
def test_s1_to_s4_decisions():
 expected={"happy":"APPROVE","split_overrun":"HOLD","duplicate_scanned":"REJECT","tax_inclusive":"APPROVE_WITH_NOTE"}
 for name,want in expected.items():
  s=next(x for x in samples() if x["id"]==name); v=next(x for x in VENDORS if x["gstin"]==s["invoice"].vendor_gstin); ledger=40000 if name=="split_overrun" else 0; prior=name=="duplicate_scanned"; checks=run_checks(s["invoice"],v,po_for(name),ledger,prior); con=investigate(checks,s["invoice"],po_for(name),ledger,prior) if any(x.status!='pass' for x in checks) else None
  assert decide(s["invoice"].model_dump(),[x.model_dump() for x in checks],con,Policy())["verdict"]==want
