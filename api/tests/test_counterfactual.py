from app.data import samples,VENDORS,po_for
from app.pipeline.rules import run_checks
from app.pipeline.fallback import investigate
from app.pipeline.decide import decide
from app.schemas import Policy
def test_s2_amendment_and_s4_policy():
 s=next(x for x in samples() if x['id']=='split_overrun'); v=VENDORS[1]; checks=run_checks(s['invoice'],v,po_for('split_overrun'),40000,False,Policy(cumulative_overrun_tolerance_pct=15)); assert decide(s['invoice'].model_dump(),[x.model_dump() for x in checks],investigate(checks,s['invoice'],po_for('split_overrun'),40000),Policy(cumulative_overrun_tolerance_pct=15))['verdict']=='APPROVE'
 s=next(x for x in samples() if x['id']=='tax_inclusive'); v=VENDORS[2]; checks=run_checks(s['invoice'],v,po_for('tax_inclusive')); assert decide(s['invoice'].model_dump(),[x.model_dump() for x in checks],investigate(checks,s['invoice'],po_for('tax_inclusive')),Policy(accept_tax_inclusive_reconciliation=False))['verdict']=='HOLD'
