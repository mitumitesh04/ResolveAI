from app.pipeline.validator import validate
def test_citations():
 evidence=[{"evidence_id":"EV-01","value":50000}]
 assert validate({"explanation":"Billed 50000","evidence":[{"evidence_id":"EV-01"}]},evidence)["passed"]
 assert not validate({"explanation":"Billed 60000","evidence":[{"evidence_id":"EV-01"}]},evidence)["passed"]
