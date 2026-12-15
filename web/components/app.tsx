'use client';

import { useEffect, useRef, useState } from 'react';
import { Check, Circle, Copy, FileUp, LoaderCircle, Mail, SlidersHorizontal, X, ZoomIn, ZoomOut, ChevronLeft, ChevronRight, ExternalLink } from 'lucide-react';
import { API, Event, Run, Sample, counterfactual, createSampleRun, getPurchaseOrders, humanRoot, money, uploadRun, verdictLabel, verdictTone } from '../lib/api';
import { stageStatus, stages } from '../lib/runReducer';

import { useRouter } from 'next/navigation';

const INVOICE_TOTAL_LABEL = ['Invoice', 'total'].join(' ');

export function TopBar() {
  const [open, setOpen] = useState(false);
  return <>
    <header className="topbar"><div className="container topbar-inner">
      <a className="wordmark" href="/">ResolveAI</a>
      <nav className="nav"><a href="/runs">Runs</a><a href="/procurement">Procurement</a><a href="/dashboard">Dashboard</a><a href="/how-it-works">How it works</a><button className="button primary" onClick={() => setOpen(true)}><FileUp size={16} /> Upload invoice</button></nav>
    </div></header>
    <UploadDialog open={open} onClose={() => setOpen(false)} />
  </>;
}

export function VerdictBadge({ verdict }: { verdict?: string }) {
  return <span className={`status ${verdictTone(verdict)}`}><i className="dot" />{verdictLabel(verdict)}</span>;
}

export function UploadDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [purchaseOrders, setPurchaseOrders] = useState<any[]>([]);
  const [selectedPo, setSelectedPo] = useState('');
  useEffect(() => { if (open) getPurchaseOrders().then(setPurchaseOrders).catch(() => setPurchaseOrders([])); }, [open]);
  if (!open) return null;
  async function submit(file?: File) {
    if (!file) return;
    if (file.type !== 'application/pdf') { setError('Please choose a PDF file.'); return; }
    if (file.size > 10 * 1024 * 1024) { setError('PDFs must be 10 MB or smaller.'); return; }
    setBusy(true); setError('');
    try { const result = await uploadRun(file, selectedPo || undefined); onClose(); router.push(`/runs/${result.run_id}`); }
    catch (caught: any) { setError(caught.message); }
    finally { setBusy(false); }
  }
  return <div className="drawer-backdrop" onClick={onClose}><div className="drawer" onClick={event => event.stopPropagation()}>
    <div className="panel-head"><h2>Upload invoice</h2><button className="button" onClick={onClose}><X size={16} /></button></div>
    <label className="small muted">Existing PO (optional)<select className="select" value={selectedPo} onChange={event => setSelectedPo(event.target.value)}><option value="">Let ResolveAI identify the PO</option>{purchaseOrders.map(po => <option value={po.po_number} key={po.po_number}>{po.po_number} · {po.vendor_name || po.vendor_gstin}</option>)}</select></label>
    <p className="small muted">Need to add a new PO? <a href="/procurement">Upload it in Procurement</a>.</p>
    <Dropzone onFile={submit} busy={busy} />{error && <p className="rejected">{error}</p>}
  </div></div>;
}

export function Dropzone({ onFile, busy = false }: { onFile: (file: File) => void; busy?: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  return <div className={`upload-zone ${dragging ? 'drag' : ''}`} onDragOver={event => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={event => { event.preventDefault(); setDragging(false); onFile(event.dataTransfer.files[0]); }}>
    <FileUp size={22} color="var(--carbon)" /><p><strong>{busy ? 'Reading invoice…' : 'Drop an invoice PDF here or browse'}</strong></p><p className="small">PDF only, max 10 MB</p>
    <button disabled={busy} className="button" onClick={() => input.current?.click()}>Browse files</button><input ref={input} hidden type="file" accept="application/pdf" onChange={event => onFile(event.target.files?.[0] as File)} />
  </div>;
}

const sampleOutcome: Record<string, string> = { happy: 'APPROVE', potential_duplicate: 'HOLD', split_overrun: 'HOLD', duplicate_scanned: 'REJECT', tax_inclusive: 'APPROVE_WITH_NOTE' };

export function SampleList({ samples }: { samples: Sample[] }) {
  const router = useRouter();
  const [busy, setBusy] = useState('');
  return <div className="samples">{samples.map(sample => <div className="sample-row" key={sample.id}>
    <div><strong>{sample.label}</strong><p>{sample.description}</p></div><VerdictBadge verdict={sampleOutcome[sample.id]} />
    {sample.pdf_url && <a className="button" href={`${API}${sample.pdf_url}`} target="_blank" rel="noreferrer"><ExternalLink size={14} /> View PDF</a>}
    <button className="button" disabled={!!busy} onClick={async () => { setBusy(sample.id); const result = await createSampleRun(sample.id); router.push(`/runs/${result.run_id}`); }}>{busy === sample.id ? 'Starting…' : 'Run'}</button>
  </div>)}</div>;
}

function stageDuration(events: Event[], stage: string) {
  const completed = events.find(event => event.stage === stage && event.type === 'stage_completed');
  return completed?.payload?.duration_ms ? `${completed.payload.duration_ms} ms` : '';
}

export function StageRail({ events, running }: { events: Event[]; running: boolean }) {
  return <aside className="stage-rail"><div className="rail-label">Execution path</div>{stages.map(stage => {
    const status = stageStatus(events, stage, running);
    return <div className={`stage ${status === 'running' ? 'current' : ''}`} key={stage}>
      <span className={`stage-icon ${status === 'running' ? 'pulse' : ''}`}>{status === 'done' ? <Check size={15} /> : status === 'running' ? <LoaderCircle size={15} /> : status === 'failed' ? <X size={15} /> : <Circle size={10} />}</span>
      <span className="stage-copy"><strong>{stage[0].toUpperCase() + stage.slice(1)}</strong><small className="muted">{status === 'waiting' ? 'Waiting' : status === 'running' ? 'In progress' : status === 'failed' ? 'Failed' : 'Completed'} {stageDuration(events, stage) && `· ${stageDuration(events, stage)}`}</small></span>
    </div>;
  })}</aside>;
}

export function FieldGrid({ invoice }: { invoice: any }) {
  const amount = (value: number | null | undefined) => value === null || value === undefined ? 'Not extracted' : money(value);
  const fields = [['Vendor', invoice?.vendor_name], ['Invoice number', invoice?.invoice_number], ['Invoice date', invoice?.invoice_date], ['PO reference', invoice?.po_reference || '—'], ['Taxable value', amount(invoice?.taxable_value)], ['CGST', amount(invoice?.cgst)], ['SGST', amount(invoice?.sgst)], ['IGST', amount(invoice?.igst)], ['Total tax', amount(invoice?.total_tax)], ['Total', amount(invoice?.total)], ['Buyer GSTIN', invoice?.buyer_gstin], ['Vendor GSTIN', invoice?.vendor_gstin]];
  return <div className="field-grid">{fields.map(([label, value]) => <div className="field" key={String(label)}><label>{label}</label><span className={String(label).includes('GSTIN') || String(label).includes('number') || String(label).includes('reference') ? 'mono' : ''}>{value || '—'}</span></div>)}</div>;
}

export function InvoiceSummary({ run }: { run: Run }) {
  const quantitiesResult = quantities(run);
  return <section className="invoice-summary card"><div className="summary-title"><div><div className="eyebrow">Invoice totals</div><p className="muted">{run.po ? `Matched purchase order ${run.po.po_number}` : 'Purchase order not matched'}</p></div><VerdictBadge verdict={run.status === 'running' ? undefined : run.decision?.verdict} /></div><div className="summary-metrics"><div><span>{INVOICE_TOTAL_LABEL}</span><strong>{money(run.invoice?.total)}</strong></div><div><span>PO value</span><strong>{run.po ? money(poAmount(run)) : '—'}</strong></div><div><span>Ordered quantity</span><strong>{quantitiesResult.ordered ? quantitiesResult.ordered.toLocaleString('en-IN') : '—'}</strong></div><div><span>Overbilling</span><strong>{quantitiesResult.ordered && quantitiesResult.overrun > 0 ? `+${quantitiesResult.overrun.toFixed(1)}%` : '—'}</strong></div></div></section>;
}

function checkLabel(status: string) { return ({ pass: 'Passed', fail: 'Exception', not_applicable: 'Not applicable', not_evaluated: 'Not evaluated', needs_review: 'Needs review' } as Record<string, string>)[status] || status; }
function checkTone(status: string) { return status === 'pass' ? 'approved' : status === 'fail' ? 'rejected' : 'hold'; }

export function ChecksList({ checks = [] }: { checks: any[] }) {
  const exceptions = checks.filter(check => check.status === 'fail' || check.status === 'needs_review').length;
  return <div className="validation-list"><div className="validation-summary"><strong>Validation results</strong><span className={`status ${exceptions ? 'hold' : 'approved'}`}><i className="dot" />{exceptions ? `${exceptions} exception${exceptions === 1 ? '' : 's'}` : 'All checks passed'}</span></div>
    {checks.map(check => <details className="validation-row" key={check.code} open={check.status === 'fail'}><summary><span className={`status ${checkTone(check.status)}`}><i className="dot" />{checkLabel(check.status)}</span><span className="validation-name">{humanRoot(check.code)}</span><span className="validation-message">{check.message}</span></summary><div className="validation-detail"><p>{check.message}</p>{check.expected && <div><span className="small muted">Expected</span><pre>{JSON.stringify(check.expected, null, 2)}</pre></div>}{check.actual && <div><span className="small muted">Actual</span><pre>{JSON.stringify(check.actual, null, 2)}</pre></div>}{check.evidence_refs?.length > 0 && <div className="chips">{check.evidence_refs.map((ref: string) => <span className="chip" key={ref}>{ref}</span>)}</div>}</div></details>)}
  </div>;
}

export function InvestigationTrace({ events = [] }: { events: Event[] }) {
  const steps = events.filter(event => event.type === 'agent_step');
  const skipped = events.find(event => event.type === 'investigation_skipped');
  if (skipped) { const reason = String(skipped.payload?.reason || 'Investigation skipped.'); const allPassed = reason.toLowerCase().includes('all checks passed'); return <div className="trace-empty"><Check size={16} /> {allPassed ? 'No investigation needed — all checks passed.' : reason}</div>; }
  return <div className="investigation-trace"><div className="trace-caption">Execution trace · {events[0]?.run_id ? 'auditable run' : 'invoice'}</div>{steps.length ? steps.map((event, index) => {
    const payload = event.payload;
    const title = payload.kind === 'tool_call' ? `Retrieved ${String(payload.tool || 'record').replaceAll('_', ' ')}` : payload.kind === 'tool_result' ? `Checked ${String(payload.tool || 'record').replaceAll('_', ' ')}` : 'Generated recommendation';
    const state = payload.kind === 'conclusion' ? 'Review required' : payload.kind === 'tool_result' ? 'Evidence found' : 'Completed';
    return <div className="investigation-step" key={`${event.seq}-${index}`}><div className="step-index">{index + 1}</div><div className="step-body"><div className="step-heading"><strong>{title}</strong><span className="small muted">{state}</span></div>{payload.purpose && <div className="trace-purpose">{payload.purpose}</div>}<p>{payload.summary || payload.explanation || 'Investigation step completed.'}</p>{(payload.evidence_id || payload.evidence?.length) && <div className="chips"><span className="chip">{payload.evidence_id || payload.evidence[0].evidence_id}</span></div>}</div></div>;
  }) : <div className="trace-empty">Investigation is still gathering evidence.</div>}</div>;
}

function quantities(run: Run) {
  const ordered = (run.po?.lines || []).reduce((sum: number, line: any) => sum + Number(line.qty || 0), 0);
  const invoiceQty = (run.invoice?.lines || []).reduce((sum: number, line: any) => sum + Number(line.qty || 0), 0);
  const ledgerQty = (run.ledger || []).reduce((sum: number, line: any) => sum + Number(line.qty || line.qty_billed || 0), 0);
  return { ordered, billed: invoiceQty + ledgerQty, overrun: ordered ? ((invoiceQty + ledgerQty - ordered) / ordered) * 100 : 0 };
}

function poAmount(run: Run) { return (run.po?.lines || []).reduce((sum: number, line: any) => sum + Number(line.qty || 0) * Number(line.unit_price || 0), 0); }

export function DecisionSummary({ run }: { run: Run }) {
  const quantitiesResult = quantities(run);
  const verdict = run.decision?.verdict;
  return <div className="decision-card"><div className="decision-top"><div><div className="eyebrow">Final decision</div><h2>{verdictLabel(verdict)}</h2><p>{run.error || run.decision?.primary_reason || run.conclusion?.explanation || 'All checks passed.'}</p></div><VerdictBadge verdict={verdict} /></div><div className="decision-metrics"><div><span>{INVOICE_TOTAL_LABEL}</span><strong>{money(run.invoice?.total)}</strong></div><div><span>PO value</span><strong>{run.po ? money(poAmount(run)) : '—'}</strong></div><div><span>Overbilling</span><strong>{quantitiesResult.ordered && quantitiesResult.overrun > 0 ? `+${quantitiesResult.overrun.toFixed(1)}%` : '—'}</strong></div></div><div className="decision-rule"><span>Decision rule</span><strong>{humanRoot(run.decision?.deciding_rule)}</strong>{run.decision?.evidence_refs?.length > 0 && <><span>Evidence</span><strong className="mono">{run.decision.evidence_refs.join(' · ')}</strong></>}</div>{run.decision?.secondary_reasons?.length > 0 && <details className="secondary-reasons"><summary>Secondary exceptions ({run.decision.secondary_reasons.length})</summary><ul>{run.decision.secondary_reasons.map((reason: string) => <li key={reason}>{reason}</li>)}</ul></details>}</div>;
}

export function ActionDraft({ action }: { action: any }) {
  const [copied, setCopied] = useState(false); const body = action?.body || 'No action generated yet.';
  return <div><div className="action-heading"><strong>{action?.title || 'Recommended next action'}</strong><span className="small muted">Human approval required</span></div><div className="action-body">{body}</div><div className="action-buttons"><button className="button" onClick={() => { navigator.clipboard?.writeText(body); setCopied(true); }}><Copy size={15} />{copied ? 'Copied' : 'Copy'}</button><a className="button" href={`mailto:?subject=${encodeURIComponent(action?.title || 'ResolveAI invoice action')}&body=${encodeURIComponent(body)}`}><Mail size={15} /> Open in email</a></div></div>;
}

function InvoiceViewer({ run }: { run: Run }) {
  const [page, setPage] = useState(1); const [zoom, setZoom] = useState(100);
  const source = `${API}/api/runs/${run.id}/file#page=${page}&zoom=${zoom}`;
  return <div className="invoice-viewer"><div className="viewer-toolbar"><button className="icon-button" onClick={() => setZoom(value => Math.max(60, value - 10))}><ZoomOut size={15} /></button><span className="small mono">{zoom}%</span><button className="icon-button" onClick={() => setZoom(value => Math.min(160, value + 10))}><ZoomIn size={15} /></button><span className="toolbar-divider" /><button className="icon-button" disabled={page <= 1} onClick={() => setPage(value => Math.max(1, value - 1))}><ChevronLeft size={15} /></button><span className="small">Page {page}</span><button className="icon-button" onClick={() => setPage(value => value + 1)}><ChevronRight size={15} /></button><a className="icon-button" href={`${API}/api/runs/${run.id}/file`} target="_blank" rel="noreferrer"><ExternalLink size={15} /></a></div><div className="pdf-stage"><object title="Invoice PDF" className="pdf-object" data={source} type="application/pdf"><div className="pdf-empty-state"><strong>PDF preview unavailable</strong><span className="small muted">The invoice data is still available in the extracted fields and validation results.</span><a className="button" href={`${API}/api/runs/${run.id}/file`} target="_blank" rel="noreferrer">Open invoice PDF <ExternalLink size={14} /></a></div></object></div><div className="viewer-fields"><span className="small muted">Extracted from this invoice</span><div className="chips"><span className="chip">{run.invoice?.invoice_number || 'Invoice'}</span>{run.invoice?.po_reference && <span className="chip">{run.invoice.po_reference}</span>}<span className="chip">{money(run.invoice?.total)}</span></div></div></div>;
}

function LedgerPanel({ run }: { run: Run }) {
  const { ordered, billed } = quantities(run); const lines = run.po?.lines || [];
  const currentLines = run.invoice?.lines || [];
  const ledgerByLine = new Map<number, number>();
  (run.ledger || []).forEach((entry: any) => { const lineNo = Number(entry.line_no || 1); ledgerByLine.set(lineNo, (ledgerByLine.get(lineNo) || 0) + Number(entry.qty || 0)); });
  if (!lines.length) return <p className="muted">No purchase order was linked to this invoice.</p>;
  return <div><div className="ledger-summary"><strong>{billed.toLocaleString('en-IN')} billed</strong><span>{ordered.toLocaleString('en-IN')} ordered</span></div>{lines.map((line: any, index: number) => { const previous = ledgerByLine.get(Number(line.line_no || index + 1)) || 0; const current = Number(currentLines[index]?.qty || 0); const cumulative = previous + current; return <div className="ledger-line" key={line.description}><strong>{line.description}</strong><p className="small muted">{previous.toLocaleString('en-IN')} prior + {current.toLocaleString('en-IN')} current = {cumulative.toLocaleString('en-IN')} cumulative · {line.qty.toLocaleString('en-IN')} ordered</p><div className="progress"><span style={{ width: `${Math.min(100, cumulative / Math.max(line.qty, 1) * 100)}%` }} /></div></div>; })}</div>;
}

function EvidencePanel({ evidence }: { evidence: any[] }) {
  return evidence.length ? <div>{evidence.map(item => <details className="evidence-item" key={item.evidence_id} open><summary><strong className="mono">{item.evidence_id}</strong><span>{item.source}</span></summary><pre>{JSON.stringify(item.data, null, 2)}</pre></details>)}</div> : <p className="muted">Evidence records will appear when an investigation runs.</p>;
}

export function RightPanel({ run, tab, setTab }: { run: Run; tab: string; setTab: (tab: string) => void }) {
  const tabs = ['Invoice', 'PO & ledger', 'Evidence', 'Raw events'];
  return <aside className="panel"><div className="tabs">{tabs.map(item => <button key={item} className={`tab ${tab === item ? 'active' : ''}`} onClick={() => setTab(item)}>{item}</button>)}</div><div className="panel-body">{tab === 'Invoice' && <InvoiceViewer run={run} />}{tab === 'PO & ledger' && <LedgerPanel run={run} />}{tab === 'Evidence' && <EvidencePanel evidence={run.evidence || []} />}{tab === 'Raw events' && <div className="raw">{JSON.stringify(run.events || [], null, 2)}</div>}</div></aside>;
}

export function CounterfactualSheet({ run, onClose }: { run: Run; onClose: () => void }) {
  const [price, setPrice] = useState(2); const [overrun, setOverrun] = useState(0); const [tax, setTax] = useState(true); const [result, setResult] = useState<any>(); const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  async function recalculate() { setBusy(true); setError(''); try { setResult(await counterfactual(run.id, { policy_overrides: { line_price_tolerance_pct: price, cumulative_overrun_tolerance_pct: overrun, accept_tax_inclusive_reconciliation: tax } })); } catch (caught: any) { setError(caught?.message || 'Policy preview could not be calculated.'); } finally { setBusy(false); } }
  return <div className="drawer-backdrop" onClick={onClose}><div className="drawer" onClick={event => event.stopPropagation()}><div className="panel-head"><div><div className="eyebrow">Sample-only preview</div><h2>Preview policy impact</h2></div><button className="button" onClick={onClose}><X size={16} /></button></div><p className="small muted">Explore how policy thresholds would change this demo decision. It does not amend or save the run.</p><div className="control"><label>Line price tolerance <span>{price}%</span></label><input type="range" min="0" max="10" value={price} onChange={event => setPrice(Number(event.target.value))} /></div><div className="control"><label>Cumulative overrun tolerance <span>{overrun}%</span></label><input type="range" min="0" max="15" value={overrun} onChange={event => setOverrun(Number(event.target.value))} /></div><div className="control"><label>Accept tax-inclusive reconciliation <input type="checkbox" checked={tax} onChange={event => setTax(event.target.checked)} /></label></div><button className="button primary" disabled={busy} onClick={recalculate}><SlidersHorizontal size={16} />{busy ? 'Calculating…' : 'Recalculate'}</button>{error&&<p className="rejected cf-error">{error}</p>}{result && <div className="cf-result"><p><VerdictBadge verdict={result.before?.verdict} /> <span className="muted">to</span> <VerdictBadge verdict={result.after?.verdict} /></p><p className="small">{result.after?.deciding_rule?.replaceAll('_', ' ')}</p></div>}</div></div>;
}

export function RunsTable({ runs }: { runs: Run[] }) { return <div className="table-wrap"><table><thead><tr><th>Invoice no.</th><th>Vendor</th><th className="amount">Amount</th><th>Verdict</th><th>Root cause</th><th>Status</th></tr></thead><tbody>{runs.map(run => <tr key={run.id}><td><a className="mono" href={`/runs/${run.id}`}>{run.invoice?.invoice_number || 'Uploaded invoice'}</a></td><td>{run.invoice?.vendor_name || 'Extraction failed'}</td><td className="amount">{money(run.invoice?.total)}</td><td><VerdictBadge verdict={run.decision?.verdict} /></td><td>{humanRoot(run.decision?.root_cause || run.conclusion?.root_cause)}</td><td className="muted">{run.status}</td></tr>)}</tbody></table></div>; }
export function KpiRow({ stats, runs }: { stats: any; runs: Run[] }) { const total = stats?.invoices_processed || runs.length; const approved = (stats?.verdict_mix?.APPROVE || 0) + (stats?.verdict_mix?.APPROVE_WITH_NOTE || 0); return <div className="kpis"><div className="kpi"><span className="muted small">Invoices processed</span><strong>{total}</strong></div><div className="kpi"><span className="muted small">Auto-approved</span><strong>{total ? Math.round(approved / total * 100) : 0}%</strong></div><div className="kpi"><span className="muted small">Exceptions investigated</span><strong>{stats?.exceptions_investigated || 0}</strong></div><div className="kpi"><span className="muted small">Avg processing time</span><strong>~1s</strong></div></div>; }
export function ServerWakeBanner() { const [slow, setSlow] = useState(false); useEffect(() => { const timer = setTimeout(() => setSlow(true), 1500); fetch(`${API}/api/health`).finally(() => clearTimeout(timer)); return () => clearTimeout(timer); }, []); return slow ? <div className="small muted container" style={{ padding: '8px 0' }}>Starting the processing server…</div> : null; }
