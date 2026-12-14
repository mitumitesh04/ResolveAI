from app.data import samples
from app.main import po_for_invoice


def test_extracted_po_reference_matches_existing_database_record():
    invoice = samples()[0]["invoice"].model_copy(update={"po_reference": "PO-CS-2026-0441"})
    matched = po_for_invoice(invoice)
    assert matched is not None
    assert matched["po_number"] == "PO-CS-2026-0441"
    assert [line["description"] for line in matched["lines"]] == [
        "Ergonomic office chair – CS-E200",
        "Dual-monitor desk mount – CS-DM10",
    ]
