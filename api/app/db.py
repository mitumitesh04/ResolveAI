"""SQLite persistence and idempotent application initialization."""
import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "resolveai.db"

def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection

def _ensure_columns(connection: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    for name, definition in columns.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

def initialize_db() -> sqlite3.Connection:
    """Create the schema and baseline records without deleting uploaded data."""
    connection = connect()
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS vendors(id TEXT PRIMARY KEY,name TEXT,gstin TEXT,state_code TEXT,address TEXT,bank_account_last4 TEXT,bank_account_number TEXT,bank_ifsc TEXT,approved INTEGER);
        CREATE TABLE IF NOT EXISTS purchase_orders(id TEXT PRIMARY KEY,po_number TEXT UNIQUE,vendor_id TEXT,issue_date TEXT,required_by TEXT,status TEXT,currency TEXT,lines_json TEXT,amendments_json TEXT,source_document TEXT,verification_status TEXT,extraction_json TEXT,document_hash TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS po_ledger(id INTEGER PRIMARY KEY AUTOINCREMENT,po_id TEXT,line_no INTEGER,invoice_id TEXT,qty_billed REAL,amount_billed REAL,created_at TEXT);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,status TEXT,stage TEXT,verdict TEXT,root_cause TEXT,started_at TEXT,finished_at TEXT,duration_ms INTEGER,agent_mode_used TEXT,sample_id TEXT,filename TEXT,file_path TEXT,po_reference_override TEXT,extraction_json TEXT,checks_json TEXT,evidence_json TEXT,conclusion_json TEXT,decision_json TEXT,action_json TEXT);
        CREATE TABLE IF NOT EXISTS run_events(id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT,seq INTEGER,ts TEXT,stage TEXT,type TEXT,payload_json TEXT,UNIQUE(run_id,seq));
    """)
    _ensure_columns(connection, "purchase_orders", {"source_document": "TEXT", "verification_status": "TEXT", "extraction_json": "TEXT", "document_hash": "TEXT"})
    _ensure_columns(connection, "vendors", {"approved": "INTEGER", "bank_account_number": "TEXT"})
    _ensure_columns(connection, "runs", {"filename": "TEXT", "file_path": "TEXT", "po_reference_override": "TEXT"})
    connection.commit()

    from app.data import DUPLICATE_HISTORY, LEDGER_HISTORY, PURCHASE_ORDERS, VENDORS, po_for, samples
    for vendor in VENDORS:
        connection.execute("INSERT OR IGNORE INTO vendors (id,name,gstin,state_code,address,bank_account_last4,bank_ifsc,approved) VALUES (?,?,?,?,?,?,?,?)", (vendor["id"], vendor["name"], vendor["gstin"], vendor["state_code"], "", vendor.get("bank_account_last4"), vendor.get("bank_ifsc"), int(vendor["approved"]) if vendor.get("approved") is not None else None))

    seeded_po_numbers = {po["po_number"] for po in PURCHASE_ORDERS}
    sample_pos = []
    for sample in samples():
        po = po_for(sample["id"])
        if po and po["po_number"] not in seeded_po_numbers:
            vendor = next((item for item in VENDORS if item["gstin"] == sample["invoice"].vendor_gstin), None)
            if vendor:
                sample_pos.append({"po_number": po["po_number"], "vendor_id": vendor["id"], "issue_date": "2026-12-01", "required_by": po.get("required_by"), "currency": "INR", "lines": po["lines"], "source_document": po.get("source_document"), "extraction": po})
    all_pos = sample_pos + [{"po_number": po["po_number"], "vendor_id": po["vendor_id"], "issue_date": po.get("issue_date", "2026-12-02"), "required_by": po.get("required_by"), "currency": po.get("currency", "INR"), "lines": po["lines"], "source_document": po.get("source_document"), "extraction": po} for po in PURCHASE_ORDERS]
    for po in all_pos:
        connection.execute("INSERT OR IGNORE INTO purchase_orders (id,po_number,vendor_id,issue_date,required_by,status,currency,lines_json,amendments_json,source_document,verification_status,extraction_json,document_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (po["po_number"], po["po_number"], po["vendor_id"], po["issue_date"], po.get("required_by"), "open", po["currency"], json.dumps(po["lines"]), json.dumps([]), po.get("source_document"), "verified", json.dumps(po["extraction"]), None))
    for po in PURCHASE_ORDERS:
        for prior in po.get("prior_billing", []):
            connection.execute("INSERT OR IGNORE INTO po_ledger (po_id,line_no,invoice_id,qty_billed,amount_billed,created_at) SELECT ?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM po_ledger WHERE po_id=? AND line_no=? AND invoice_id=?)", (po["po_number"], prior["line_no"], prior["invoice_number"], prior["qty_billed"], prior["amount_billed"], "2026-12-10", po["po_number"], prior["line_no"], prior["invoice_number"]))
    for prior in LEDGER_HISTORY:
        connection.execute("INSERT OR IGNORE INTO po_ledger (po_id,line_no,invoice_id,qty_billed,amount_billed,created_at) SELECT ?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM po_ledger WHERE po_id=? AND line_no=? AND invoice_id=?)", (prior["po_number"], prior["line_no"], prior["invoice_number"], prior["qty_billed"], prior["amount_billed"], "2026-12-10", prior["po_number"], prior["line_no"], prior["invoice_number"]))
    for prior in DUPLICATE_HISTORY:
        connection.execute("INSERT OR IGNORE INTO runs (id,status,stage,verdict,sample_id,extraction_json,decision_json) VALUES (?,?,?,?,?,?,?)", (f"history-{prior['invoice_number']}", "completed", "resolve", "APPROVE", "history", json.dumps(prior), json.dumps({"verdict": "APPROVE"})))
    connection.commit()
    return connection
