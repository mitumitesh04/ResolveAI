'use client';

import { useEffect, useState } from 'react';
import { ExternalLink, FileUp, LoaderCircle, Search } from 'lucide-react';
import { API, apiErrorMessage, PurchaseOrder, VendorInput, createVendor, extractPurchaseOrder, getPurchaseOrders, getVendors, money, savePurchaseOrder, updateVendor } from '../../lib/api';
import { ApiErrorNotice, TopBar } from '../../components/app';

const emptyDraft = { po_number: '', supplier_name: '', supplier_gstin: '', po_date: '', required_by: '', currency: 'INR', lines: [] as any[] };
type VendorDraft = { id?: string; name: string; gstin: string; approval: 'pending' | 'approved' | 'rejected'; bankAccountNumber: string; bankIfsc: string; bankAccountLast4?: string | null; bankAccountPresent?: boolean; clearBankAccount: boolean };
const emptyVendorDraft: VendorDraft = { name: '', gstin: '', approval: 'pending', bankAccountNumber: '', bankIfsc: '', clearBankAccount: false };
const normalizedGstin = (value: string) => value.replace(/[^a-z0-9]/gi, '').toUpperCase();

export default function ProcurementPage() {
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [query, setQuery] = useState('');
  const [draft, setDraft] = useState<any>(emptyDraft);
  const [token, setToken] = useState<string>();
  const [hash, setHash] = useState<string>();
  const [source, setSource] = useState('');
  const [message, setMessage] = useState('');
  const [messageTone, setMessageTone] = useState<'info' | 'review' | 'success' | 'error'>('info');
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [busyAction, setBusyAction] = useState<'upload' | 'save'>('upload');
  const [vendorDraft, setVendorDraft] = useState<VendorDraft>(emptyVendorDraft);
  const [vendorLookupMessage, setVendorLookupMessage] = useState('');

  async function refresh(value = query) {
    try {
      setOrders(await getPurchaseOrders(value));
      setLoadError('');
    } catch (error) {
      setLoadError(apiErrorMessage(error));
    }
  }
  async function loadVendorForGstin(gstin: string, supplierName: string) {
    const key = normalizedGstin(gstin);
    if (!key) {
      setVendorDraft({ ...emptyVendorDraft, name: supplierName, gstin });
      setVendorLookupMessage('Enter the supplier GSTIN to load or create its vendor record.');
      return;
    }
    try {
      const matches = await getVendors(gstin);
      const existing = matches.find(vendor => normalizedGstin(vendor.gstin) === key);
      if (existing) {
        setVendorDraft({
          id: existing.id,
          name: existing.name,
          gstin: existing.gstin,
          approval: existing.approved === true ? 'approved' : existing.approved === false ? 'rejected' : 'pending',
          bankAccountNumber: '',
          bankIfsc: existing.bank_ifsc || '',
          bankAccountLast4: existing.bank_account_last4,
          bankAccountPresent: existing.bank_account_present,
          clearBankAccount: false,
        });
        setDraft((current: any) => ({ ...current, supplier_name: existing.name }));
        setVendorLookupMessage('Existing vendor record loaded by GSTIN. Changes will be saved with this PO.');
      } else {
        setVendorDraft({ ...emptyVendorDraft, name: supplierName, gstin });
        setVendorLookupMessage('No vendor record matches this GSTIN. A pending vendor record will be saved with this PO.');
      }
    } catch (error) {
      setVendorDraft({ ...emptyVendorDraft, name: supplierName, gstin });
      setVendorLookupMessage(`Vendor lookup failed: ${apiErrorMessage(error)}`);
    }
  }
  useEffect(() => { refresh(''); }, []);

  async function saveVendorForDraft() {
    const payload: VendorInput = {
      name: draft.supplier_name,
      gstin: draft.supplier_gstin,
      approved: vendorDraft.approval === 'pending' ? null : vendorDraft.approval === 'approved',
      bank_ifsc: vendorDraft.bankIfsc.trim() || null,
      clear_bank_account: vendorDraft.clearBankAccount,
      ...(vendorDraft.bankAccountNumber.trim() ? { bank_account_number: vendorDraft.bankAccountNumber.trim() } : {}),
    };
    const key = normalizedGstin(draft.supplier_gstin || '');
    let vendorId = vendorDraft.id && normalizedGstin(vendorDraft.gstin) === key ? vendorDraft.id : undefined;
    if (!vendorId) {
      const matches = await getVendors(draft.supplier_gstin || '');
      vendorId = matches.find(vendor => normalizedGstin(vendor.gstin) === key)?.id;
    }
    return vendorId ? updateVendor(vendorId, payload) : createVendor(payload);
  }

  async function selectFile(file?: File) {
    if (!file || busy) return;
    setBusy(true);
    setBusyAction('upload');
    setMessage('Uploading and extracting the purchase order…');
    setMessageTone('info');
    try {
      const result = await extractPurchaseOrder(file);
      if (result.duplicate) {
        setMessage(`PO ${result.existing_po.po_number} is already saved and appears in Existing purchase orders.`);
        setMessageTone('success');
        setDraft(emptyDraft);
        setVendorDraft(emptyVendorDraft);
        setVendorLookupMessage('');
        setToken(undefined);
        setHash(undefined);
        setSource('');
        await refresh('');
      } else {
        setDraft(result.draft);
        setVendorLookupMessage('Looking up the supplier in the vendor records…');
        await loadVendorForGstin(result.draft.supplier_gstin || '', result.draft.supplier_name || '');
        setToken(result.document_token);
        setHash(result.document_hash);
        setSource(result.source);
        const validationErrors = result.validation_errors || [];
        setMessage(validationErrors.length
          ? `PO uploaded and extracted. Review the fields below: ${validationErrors.join(' ')}`
          : 'PO uploaded and extracted. Review the fields below, then select Verify and save PO to add it to Procurement.');
        setMessageTone('review');
      }
    } catch (error) {
      setMessage(apiErrorMessage(error));
      setMessageTone('error');
    } finally {
      setBusy(false);
    }
  }

  function updateLine(index: number, key: string, value: string) {
    setDraft((current: any) => ({ ...current, lines: current.lines.map((line: any, lineIndex: number) => lineIndex === index ? { ...line, [key]: ['qty', 'unit_price', 'amount'].includes(key) ? (value === '' ? null : Number(value)) : value } : line) }));
  }

  async function save() {
    if (busy) return;
    if (!draft.supplier_gstin?.trim()) {
      setMessage('Supplier GSTIN is missing. Enter it in the PO review before saving; ResolveAI uses it to find or create the vendor record.');
      setMessageTone('error');
      return;
    }
    setBusy(true);
    setBusyAction('save');
    setMessage('Verifying and saving the purchase order…');
    setMessageTone('info');
    let poSaved = false;
    try {
      const result = await savePurchaseOrder(draft, token, hash);
      poSaved = true;
      await saveVendorForDraft();
      setMessage(result.duplicate
        ? `Vendor details saved. PO ${result.purchase_order.po_number} was already saved and the procurement list has been refreshed.`
        : `Vendor details and PO ${result.purchase_order.po_number} saved. It now appears in Existing purchase orders.`);
      setMessageTone('success');
      setDraft(emptyDraft);
      setVendorDraft(emptyVendorDraft);
      setVendorLookupMessage('');
      setToken(undefined);
      setHash(undefined);
      setSource('');
      await refresh('');
    } catch (error) {
      setMessage(poSaved
        ? `PO saved, but vendor details were not updated: ${apiErrorMessage(error)}`
        : apiErrorMessage(error));
      setMessageTone('error');
    } finally {
      setBusy(false);
    }
  }

  return <>
    <TopBar />
    <main className="container">
      <section className="page-head">
        <div className="eyebrow">Procurement</div>
        <h1>Purchase orders</h1>
        <p className="lede">Upload a PO for review or select an existing procurement record while processing an invoice.</p>
      </section>
      {loadError && <ApiErrorNotice message={loadError} />}
      <section className="card">
        <div className="card-heading">
          <div>
            <h2>Add a purchase order</h2>
            <p className="muted">Uploading extracts the PDF only. Review the fields and select “Verify and save PO” to add it to Procurement.</p>
          </div>
          {source && <span className="chip">Read from {source}</span>}
        </div>
        <label className="button primary" aria-disabled={busy}>
          {busy ? <LoaderCircle className="po-upload-spinner" size={15} /> : <FileUp size={15} />}
          {busy ? busyAction === 'upload' ? 'Uploading and extracting…' : 'Saving PO…' : 'Upload PO PDF'}
          <input
            hidden
            type="file"
            accept="application/pdf"
            disabled={busy}
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              void selectFile(file);
            }}
          />
        </label>
        {message && <div className={`po-upload-status po-upload-status--${messageTone}`} role={messageTone === 'error' ? 'alert' : 'status'}>
          {busy ? <LoaderCircle className="po-upload-spinner" size={16} /> : <span className="po-upload-status-dot" aria-hidden="true" />}
          <span>{message}</span>
        </div>}
        {draft.lines?.length > 0 && <div className="po-editor">
          <div className="field-grid">
            <label className="field">PO number<input className="input" value={draft.po_number || ''} onChange={event => setDraft({ ...draft, po_number: event.target.value })} /></label>
            <label className="field">Supplier / vendor name<input className="input" value={draft.supplier_name || ''} onChange={event => {
              const name = event.target.value;
              setDraft({ ...draft, supplier_name: name });
              setVendorDraft(current => ({ ...current, name }));
            }} /></label>
            <label className="field">Supplier / vendor GSTIN<input className="input" value={draft.supplier_gstin || ''} onChange={event => {
              const gstin = event.target.value;
              setDraft({ ...draft, supplier_gstin: gstin });
              setVendorDraft({ ...emptyVendorDraft, name: draft.supplier_name || '', gstin });
              setVendorLookupMessage('Lookup the vendor record when the GSTIN field loses focus.');
            }} onBlur={event => { void loadVendorForGstin(event.target.value, draft.supplier_name || ''); }} /></label>
            <label className="field">PO date<input className="input" type="date" value={draft.po_date || ''} onChange={event => setDraft({ ...draft, po_date: event.target.value })} /></label>
            <label className="field">Required by<input className="input" type="date" value={draft.required_by || ''} onChange={event => setDraft({ ...draft, required_by: event.target.value })} /></label>
          </div>
          <div className="vendor-inline">
            <div className="vendor-inline-heading">
              <div>
                <h3>Vendor approval and payment details</h3>
                <p className="muted small">{vendorLookupMessage || 'Approval and banking details are saved to the vendor record with this PO.'}</p>
              </div>
              {vendorDraft.id && <span className="chip">Matched by GSTIN</span>}
            </div>
            <div className="field-grid">
              <label className="field">Approval status<select className="select" value={vendorDraft.approval} onChange={event => setVendorDraft({ ...vendorDraft, approval: event.target.value as VendorDraft['approval'] })}>
                <option value="pending">Pending / not recorded</option>
                <option value="approved">Approved</option>
                <option value="rejected">Rejected</option>
              </select></label>
              <label className="field">Bank account number<input className="input" type="password" autoComplete="new-password" value={vendorDraft.bankAccountNumber} disabled={vendorDraft.clearBankAccount} placeholder={vendorDraft.bankAccountPresent ? `Saved account ending ${vendorDraft.bankAccountLast4 || '••••'}; enter to replace` : 'Enter verified account number'} onChange={event => setVendorDraft({ ...vendorDraft, bankAccountNumber: event.target.value })} /></label>
              <label className="field">IFSC code<input className="input" value={vendorDraft.bankIfsc} onChange={event => setVendorDraft({ ...vendorDraft, bankIfsc: event.target.value })} /></label>
            </div>
            {vendorDraft.bankAccountPresent && <label className="vendor-clear-account"><input type="checkbox" checked={vendorDraft.clearBankAccount} onChange={event => setVendorDraft({ ...vendorDraft, clearBankAccount: event.target.checked, bankAccountNumber: '' })} /> Clear saved bank account</label>}
          </div>
          <div className="table-wrap"><table><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead><tbody>{draft.lines.map((line: any, index: number) => <tr key={index}><td><input className="input" value={line.description || ''} onChange={event => updateLine(index, 'description', event.target.value)} /></td><td><input className="input" type="number" value={line.qty ?? ''} onChange={event => updateLine(index, 'qty', event.target.value)} /></td><td><input className="input" type="number" value={line.unit_price ?? ''} onChange={event => updateLine(index, 'unit_price', event.target.value)} /></td><td><input className="input" type="number" value={line.amount ?? ''} onChange={event => updateLine(index, 'amount', event.target.value)} /></td></tr>)}</tbody></table></div>
          <button className="button primary" disabled={busy} onClick={save}>{busy && busyAction === 'save' ? 'Saving vendor and PO…' : 'Verify and save PO'}</button>
        </div>}
      </section>
      <section className="section">
        <div className="section-head">
          <div>
            <h2>Existing purchase orders</h2>
            <p className="muted">Search by PO number or vendor, then use the record during invoice upload.</p>
          </div>
        </div>
        <div className="toolbar">
          <input className="input" placeholder="Search PO or vendor" value={query} onChange={event => setQuery(event.target.value)} />
          <button className="button" onClick={() => refresh()}><Search size={15} /> Search</button>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>PO number</th><th>Vendor</th><th>Issue date</th><th>Status</th><th>Verification</th><th /></tr></thead>
            <tbody>{orders.map(order => <tr key={order.po_number}>
              <td className="mono">{order.po_number}</td>
              <td>{order.vendor_name}</td>
              <td>{order.issue_date || '—'}</td>
              <td>{order.status || '—'}</td>
              <td>{order.verification_status || '—'}</td>
              <td><a className="button" href={`${API}/api/purchase-orders/${encodeURIComponent(order.po_number)}/file`} target="_blank" rel="noreferrer"><ExternalLink size={14} /> PO PDF</a></td>
            </tr>)}</tbody>
          </table>
          {!orders.length && <div className="empty">No purchase orders match this search.</div>}
        </div>
      </section>
    </main>
  </>;
}
