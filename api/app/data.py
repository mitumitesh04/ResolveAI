from datetime import date
from app.schemas import ExtractedInvoice, Line

VENDORS=[
 {"id":"V001","name":"Sharma Industrial Supplies","gstin":"29ABCPS1234K1Z5","state_code":"29","bank_account_last4":"4821","bank_ifsc":"DEMO0000123","approved":True},
 {"id":"V002","name":"Kaveri Packaging Co.","gstin":"29AAGFK5678L1ZQ","state_code":"29","bank_account_last4":"7319","bank_ifsc":"DEMO0000456","approved":True},
 {"id":"V003","name":"Nimbus Cloud Services Pvt Ltd","gstin":"27AADCN9012P1Z3","state_code":"27","bank_account_last4":"9054","bank_ifsc":"DEMO0000789","approved":True},
 {"id":"V004","name":"Deccan Logistics","gstin":"36AAEFD3456Q1Z8","state_code":"36","bank_account_last4":"6634","bank_ifsc":"SBIN0020911","approved":True},
 {"id":"V005","name":"Cedar & Stone Office Systems","gstin":"29AABCC4821M1Z5","state_code":"29","bank_account_last4":"9123","bank_ifsc":"DEMO0000456","approved":True},
 {"id":"V006","name":"Orbital Workspace Solutions","gstin":"29AABCO7712K1Z2","state_code":"29","bank_account_last4":"4321","bank_ifsc":"DEMO0000789","approved":True},
 {"id":"V007","name":"Northstar Office Systems","gstin":"29AABCN4821K1Z6","state_code":"29","bank_account_last4":None,"bank_ifsc":None,"approved":None},
]

PURCHASE_ORDERS = [
 {"po_number":"PO-CS-2026-0441","vendor_id":"V005","lines":[{"description":"Ergonomic office chair – CS-E200","qty":60,"unit_price":1500},{"description":"Dual-monitor desk mount – CS-DM10","qty":30,"unit_price":1000}],"prior_billing":[{"invoice_number":"CS-2026-1102","line_no":1,"qty_billed":10,"amount_billed":15000},{"invoice_number":"CS-2026-1102","line_no":2,"qty_billed":10,"amount_billed":10000}]},
 {"po_number":"PO-MER-2026-0318","vendor_id":"V006","lines":[{"description":"Ergonomic office chair OS-200","qty":10,"unit_price":1000},{"description":"Dual-monitor desk mount DM-10","qty":10,"unit_price":1000}]},
 {"po_number":"ABS/PO/26-27/1196","vendor_id":"V007","issue_date":"2026-12-02","required_by":"2026-12-20","source_document":"data/purchase_orders/ABS_PO_26-27_1196.pdf","lines":[{"line_no":1,"description":"Ergonomic task chair – Model NXT-5","hsn":"9401","qty":15,"uom":"Nos.","unit_price":8000,"amount":120000},{"line_no":2,"description":"Height-adjustable monitor arm","hsn":"8473","qty":10,"uom":"Nos.","unit_price":3000,"amount":30000}],"prior_billing":[]},
]

LEDGER_HISTORY = [
 {"po_number":"PO-2050","line_no":1,"invoice_number":"KP/26-27/0391","qty_billed":20000,"amount_billed":200000},
 {"po_number":"PO-2050","line_no":1,"invoice_number":"KP/26-27/0402","qty_billed":20000,"amount_billed":200000},
]

DUPLICATE_HISTORY = [
 {"invoice_number":"SIS/26-27/0171","vendor_gstin":"29ABCPS1234K1Z5","po_reference":"PO-2033","total":177000,"lines":[{"description":"Industrial safety gloves","qty":200,"unit_price":450},{"description":"Industrial safety helmets","qty":50,"unit_price":1200}]},
]
def samples():
 return [
  {"id":"happy","label":"Happy path","description":"Clean Cedar invoice with exact PO, ledger and tax matches.","pdf_file":"happy_clean.pdf","invoice":ExtractedInvoice(vendor_name=VENDORS[4]["name"],vendor_gstin=VENDORS[4]["gstin"],invoice_number="CS-2026-1184",invoice_date=date(2026,12,14),po_reference="PO-CS-2026-0441",lines=[Line(description="Ergonomic office chair – CS-E200",qty=20,unit_price=1500,amount=30000),Line(description="Dual-monitor desk mount – CS-DM10",qty=10,unit_price=1000,amount=10000)],taxable_value=40000,cgst=3600,sgst=3600,igst=0,total_tax=7200,tax_breakup_present=True,total=47200,bank_account_last4="9123",bank_ifsc="DEMO0000456")},
  {"id":"potential_duplicate","label":"Potential duplicate","description":"SIS/26-27/0188 is similar to prior commercial lines but has a different invoice number.","pdf_file":"happy.pdf","invoice":ExtractedInvoice(vendor_name=VENDORS[0]["name"],vendor_gstin=VENDORS[0]["gstin"],invoice_number="SIS/26-27/0188",invoice_date=date(2026,12,1),po_reference="PO-2041",lines=[Line(description="Industrial safety gloves",qty=200,unit_price=450,amount=90000),Line(description="Industrial safety helmets",qty=50,unit_price=1200,amount=60000)],taxable_value=150000,cgst=13500,sgst=13500,igst=0,total_tax=27000,tax_breakup_present=True,total=177000,bank_account_last4="4821",bank_ifsc="DEMO0000123")},
  {"id":"split_overrun","label":"Split PO overrun","description":"Cumulative billing exceeds the PO by 12%.","invoice":ExtractedInvoice(vendor_name=VENDORS[1]["name"],vendor_gstin=VENDORS[1]["gstin"],invoice_number="KP/26-27/0455",invoice_date=date(2026,12,1),po_reference="PO-2050",lines=[Line(description="Corrugated cartons, 5-ply (standard export grade)",qty=16000,unit_price=10,amount=160000)],taxable_value=160000,cgst=14400,sgst=14400,igst=0,total_tax=28800,tax_breakup_present=True,total=188800,bank_account_last4="7319",bank_ifsc="DEMO0000456")},
  {"id":"duplicate_scanned","label":"Disguised duplicate","description":"A scanned invoice repeats a previously approved billing.","invoice":ExtractedInvoice(vendor_name=VENDORS[0]["name"],vendor_gstin=VENDORS[0]["gstin"],invoice_number="SIS/26-27/0171",invoice_date=date(2026,12,1),po_reference="PO-2033",lines=[Line(description="Industrial safety gloves",qty=200,unit_price=450,amount=90000),Line(description="Industrial safety helmets",qty=50,unit_price=1200,amount=60000)],taxable_value=150000,cgst=13500,sgst=13500,igst=0,total_tax=27000,tax_breakup_present=True,total=177000,bank_account_last4="4821",bank_ifsc="DEMO0000123")},
  {"id":"tax_inclusive","label":"Tax-inclusive presentation","description":"Inclusive IGST is reconciled instead of rejected.","invoice":ExtractedInvoice(vendor_name=VENDORS[2]["name"],vendor_gstin=VENDORS[2]["gstin"],invoice_number="NCS/INV/7731",invoice_date=date(2026,12,1),po_reference="PO-2062",lines=[Line(description="Annual cloud hosting subscription (12 months)",qty=1,unit_price=118000,amount=118000)],taxable_value=100000,cgst=0,sgst=0,igst=0,total_tax=0,tax_breakup_present=False,tax_inclusive_flag=True,total=118000,bank_account_last4="9054",bank_ifsc="DEMO0000789")},
 ]
def po_for(sample_id):
 if sample_id=="happy": return {"po_number":"PO-CS-2026-0441","lines":[{"description":"Ergonomic office chair – CS-E200","qty":60,"unit_price":1500},{"description":"Dual-monitor desk mount – CS-DM10","qty":30,"unit_price":1000}]}
 if sample_id=="potential_duplicate": return {"po_number":"PO-2041","lines":[{"description":"Safety gloves","qty":200,"unit_price":450},{"description":"Safety helmets","qty":50,"unit_price":1200}]}
 if sample_id=="split_overrun": return {"po_number":"PO-2050","lines":[{"description":"Corrugated boxes 5-ply","qty":50000,"unit_price":10}]}
 if sample_id=="duplicate_scanned": return {"po_number":"PO-2033","lines":[{"description":"Safety boots","qty":100,"unit_price":1800}]}
 if sample_id=="tax_inclusive": return {"po_number":"PO-2062","lines":[{"description":"Annual cloud hosting subscription","qty":1,"unit_price":100000}]}
 return {"po_number":"PO-2070","lines":[{"description":"Freight services","qty":1,"unit_price":50000}]}
