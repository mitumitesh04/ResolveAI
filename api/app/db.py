"""SQLite persistence for the restart-clean assignment demo."""
import sqlite3
import json
from pathlib import Path
DB_PATH=Path(__file__).resolve().parents[1]/"resolveai.db"
def connect():
 c=sqlite3.connect(DB_PATH); c.row_factory=sqlite3.Row; return c
def reset_seed():
 c=connect(); c.executescript("""
 DROP TABLE IF EXISTS run_events; DROP TABLE IF EXISTS runs; DROP TABLE IF EXISTS po_ledger; DROP TABLE IF EXISTS purchase_orders; DROP TABLE IF EXISTS vendors;
 CREATE TABLE vendors(id TEXT PRIMARY KEY,name TEXT,gstin TEXT,state_code TEXT,address TEXT,bank_account_last4 TEXT,bank_ifsc TEXT,approved INTEGER);
 CREATE TABLE purchase_orders(id TEXT PRIMARY KEY,po_number TEXT UNIQUE,vendor_id TEXT,issue_date TEXT,required_by TEXT,status TEXT,currency TEXT,lines_json TEXT,amendments_json TEXT,source_document TEXT,verification_status TEXT,extraction_json TEXT,document_hash TEXT UNIQUE);
 CREATE TABLE po_ledger(id INTEGER PRIMARY KEY AUTOINCREMENT,po_id TEXT,line_no INTEGER,invoice_id TEXT,qty_billed REAL,amount_billed REAL,created_at TEXT);
 CREATE TABLE runs(id TEXT PRIMARY KEY,status TEXT,stage TEXT,verdict TEXT,root_cause TEXT,started_at TEXT,finished_at TEXT,duration_ms INTEGER,agent_mode_used TEXT,sample_id TEXT,extraction_json TEXT,checks_json TEXT,evidence_json TEXT,conclusion_json TEXT,decision_json TEXT,action_json TEXT);
 CREATE TABLE run_events(id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT,seq INTEGER,ts TEXT,stage TEXT,type TEXT,payload_json TEXT,UNIQUE(run_id,seq));
 """);
 from app.data import DUPLICATE_HISTORY, LEDGER_HISTORY, VENDORS, PURCHASE_ORDERS, samples, po_for
 for v in VENDORS: c.execute("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?)",(v['id'],v['name'],v['gstin'],v['state_code'],'',v['bank_account_last4'],v['bank_ifsc'],int(v['approved']) if v['approved'] is not None else None))
 seeded_po_numbers = {p['po_number'] for p in PURCHASE_ORDERS}
 for s in samples():
  v=next(v for v in VENDORS if v['gstin']==s['invoice'].vendor_gstin); p=po_for(s['id'])
  if p['po_number'] in seeded_po_numbers: continue
  c.execute("INSERT INTO purchase_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",(p['po_number'],p['po_number'],v['id'],'2026-12-01',p.get('required_by'),'open','INR',json.dumps(p['lines']),json.dumps([]),p.get('source_document'),'verified',json.dumps(p),None))
 for p in PURCHASE_ORDERS:
  c.execute("INSERT INTO purchase_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",(p['po_number'],p['po_number'],p['vendor_id'],p.get('issue_date','2026-12-02'),p.get('required_by'),'open',p.get('currency','INR'),json.dumps(p['lines']),json.dumps([]),p.get('source_document'),'verified',json.dumps(p),None))
  for prior in p.get('prior_billing', []):
   c.execute("INSERT INTO po_ledger(po_id,line_no,invoice_id,qty_billed,amount_billed,created_at) VALUES (?,?,?,?,?,?)",(p['po_number'],prior['line_no'],prior['invoice_number'],prior['qty_billed'],prior['amount_billed'],'2026-12-10'))
 for prior in LEDGER_HISTORY:
  c.execute("INSERT INTO po_ledger(po_id,line_no,invoice_id,qty_billed,amount_billed,created_at) VALUES (?,?,?,?,?,?)",(prior['po_number'],prior['line_no'],prior['invoice_number'],prior['qty_billed'],prior['amount_billed'],'2026-12-10'))
 for prior in DUPLICATE_HISTORY:
  c.execute("INSERT INTO runs(id,status,stage,verdict,sample_id,extraction_json,decision_json) VALUES (?,?,?,?,?,?,?)",(f"history-{prior['invoice_number']}","completed","resolve","APPROVE","history",json.dumps(prior),json.dumps({"verdict":"APPROVE"})))
 c.commit(); return c
