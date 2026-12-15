'use client';

import { useEffect, useState } from 'react';
import { ExternalLink, FileUp, Search } from 'lucide-react';
import { API, PurchaseOrder, extractPurchaseOrder, getPurchaseOrders, money, savePurchaseOrder } from '../../lib/api';
import { TopBar } from '../../components/app';

const emptyDraft = { po_number: '', supplier_name: '', supplier_gstin: '', po_date: '', required_by: '', currency: 'INR', lines: [] as any[] };

export default function ProcurementPage() {
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [query, setQuery] = useState('');
  const [draft, setDraft] = useState<any>(emptyDraft);
  const [token, setToken] = useState<string>();
  const [hash, setHash] = useState<string>();
  const [source, setSource] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  async function refresh(value = query) { setOrders(await getPurchaseOrders(value)); }
  useEffect(() => { refresh(''); }, []);

  async function selectFile(file?: File) {
    if (!file) return;
    setBusy(true); setMessage('');
    try {
      const result = await extractPurchaseOrder(file);
      if (result.duplicate) {
        setMessage(`This document is already saved as ${result.existing_po.po_number}.`);
        setDraft(result.existing_po.extraction || emptyDraft);
      } else {
        setDraft(result.draft);
        setToken(result.document_token);
        setHash(result.document_hash);
        setSource(result.source);
        setMessage(result.validation_errors?.length ? result.validation_errors.join(' ') : 'Review the extracted PO before saving.');
      }
    } catch (error: any) { setMessage(error?.message || 'PO extraction failed.'); }
    finally { setBusy(false); }
  }

  function updateLine(index: number, key: string, value: string) {
    setDraft((current: any) => ({ ...current, lines: current.lines.map((line: any, lineIndex: number) => lineIndex === index ? { ...line, [key]: ['qty', 'unit_price', 'amount'].includes(key) ? (value === '' ? null : Number(value)) : value } : line) }));
  }

  async function save() {
    setBusy(true); setMessage('');
    try { const result = await savePurchaseOrder(draft, token, hash); setMessage(result.duplicate ? `PO ${result.purchase_order.po_number} already existed.` : `PO ${result.purchase_order.po_number} saved and verified.`); setDraft(result.purchase_order.extraction || emptyDraft); setToken(undefined); setHash(undefined); setSource(''); await refresh(''); }
    catch (error: any) { setMessage(error?.message || 'PO could not be saved.'); }
    finally { setBusy(false); }
  }

  return <><TopBar /><main className="container"><section className="page-head"><div className="eyebrow">Procurement</div><h1>Purchase orders</h1><p className="lede">Upload a PO for review or select an existing procurement record while processing an invoice.</p></section>
    <section className="card"><div className="card-heading"><div><h2>Add a purchase order</h2><p className="muted">The PDF is extracted independently. Verify the fields before saving.</p></div>{source && <span className="chip">Read from {source}</span>}</div><label className="button primary"><FileUp size={15} /> Upload PO PDF<input hidden type="file" accept="application/pdf" onChange={event => selectFile(event.target.files?.[0])} /></label>{message && <p className="small muted">{message}</p>}
      {draft.lines?.length > 0 && <div className="po-editor"><div className="field-grid"><label className="field">PO number<input className="input" value={draft.po_number || ''} onChange={event => setDraft({ ...draft, po_number: event.target.value })} /></label><label className="field">Supplier<input className="input" value={draft.supplier_name || ''} onChange={event => setDraft({ ...draft, supplier_name: event.target.value })} /></label><label className="field">Supplier GSTIN<input className="input" value={draft.supplier_gstin || ''} onChange={event => setDraft({ ...draft, supplier_gstin: event.target.value })} /></label><label className="field">PO date<input className="input" type="date" value={draft.po_date || ''} onChange={event => setDraft({ ...draft, po_date: event.target.value })} /></label><label className="field">Required by<input className="input" type="date" value={draft.required_by || ''} onChange={event => setDraft({ ...draft, required_by: event.target.value })} /></label></div><div className="table-wrap"><table><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead><tbody>{draft.lines.map((line: any, index: number) => <tr key={index}><td><input className="input" value={line.description || ''} onChange={event => updateLine(index, 'description', event.target.value)} /></td><td><input className="input" type="number" value={line.qty ?? ''} onChange={event => updateLine(index, 'qty', event.target.value)} /></td><td><input className="input" type="number" value={line.unit_price ?? ''} onChange={event => updateLine(index, 'unit_price', event.target.value)} /></td><td><input className="input" type="number" value={line.amount ?? ''} onChange={event => updateLine(index, 'amount', event.target.value)} /></td></tr>)}</tbody></table></div><button className="button primary" disabled={busy} onClick={save}>{busy ? 'Saving…' : 'Verify and save PO'}</button></div>}
    </section>
    <section className="section"><div className="section-head"><div><h2>Existing purchase orders</h2><p className="muted">Search by PO number or vendor, then use the record during invoice upload.</p></div></div><div className="toolbar"><input className="input" placeholder="Search PO or vendor" value={query} onChange={event => setQuery(event.target.value)} /><button className="button" onClick={() => refresh()}><Search size={15} /> Search</button></div><div className="table-wrap"><table><thead><tr><th>PO number</th><th>Vendor</th><th>Issue date</th><th>Status</th><th>Verification</th><th /></tr></thead><tbody>{orders.map(order => <tr key={order.po_number}><td className="mono">{order.po_number}</td><td>{order.vendor_name}</td><td>{order.issue_date || '—'}</td><td>{order.status || '—'}</td><td>{order.verification_status || '—'}</td><td><a className="button" href={`${API}/api/purchase-orders/${encodeURIComponent(order.po_number)}/file`} target="_blank" rel="noreferrer"><ExternalLink size={14} /> PO PDF</a></td></tr>)}</tbody></table>{!orders.length && <div className="empty">No purchase orders match this search.</div>}</div></section>
  </main></>;
}
