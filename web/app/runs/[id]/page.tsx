'use client';
import { useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import { API, apiErrorMessage, getRun, retryRun, Run, Event } from '../../../lib/api';
import { ActionDraft, ApiErrorNotice, ChecksList, CounterfactualSheet, DecisionSummary, FieldGrid, InvestigationTrace, InvoiceSummary, RightPanel, StageRail, TopBar, VerdictBadge } from '../../../components/app';

export default function RunPage(){
  const params=useParams<{id:string}>();
  const [run,setRun]=useState<Run>();
  const [events,setEvents]=useState<Event[]>([]);
  const [tab,setTab]=useState('Invoice');
  const [cf,setCf]=useState(false);
  const [retrying,setRetrying]=useState(false);
  const [retryNonce,setRetryNonce]=useState(0);
  const [apiError,setApiError]=useState('');
  useEffect(()=>{
    let active=true;
    const loadRun=()=>getRun(params.id).then(r=>{if(active){setRun(r);setEvents(r.events||[]);setApiError('')}}).catch(error=>{if(active)setApiError(apiErrorMessage(error))});
    loadRun();
    const es=new EventSource(`${API}/api/runs/${params.id}/stream`);
    es.onmessage=e=>{const ev=JSON.parse(e.data);setApiError('');setEvents(xs=>[...xs.filter(x=>x.seq!==ev.seq),ev].sort((a,b)=>a.seq-b.seq));if(ev.type==='run_completed'||ev.type==='run_failed')loadRun()};
    es.onerror=()=>{if(active)setApiError(`Live updates cannot reach the API at ${API}. Check that the backend is running.`)};
    es.addEventListener('done',()=>es.close());
    return()=>{active=false;es.close()};
  },[params.id,retryNonce]);
  const visible=events;
  if(!run)return <><TopBar/><main className="container"><div className="page-head"><p>{apiError?'Run data could not be loaded.':'Loading run…'}</p>{apiError&&<ApiErrorNotice message={apiError}/>}</div></main></>;
  const live=run.status==='running'; const verdict=run.decision?.verdict; const liveChecks=run.checks?.length?run.checks:events.filter(e=>e.type==='check_result').map(e=>e.payload);
  const canPreviewPolicy = run.sample_id !== 'uploaded';
  const poMatchCheck = run.checks?.find(check => check.code === 'PO_FOUND');
  const poNotMatched = poMatchCheck ? poMatchCheck.status !== 'pass' : !run.po;
  async function retryExtraction(){setRetrying(true);setApiError('');try{await retryRun(params.id);setEvents([]);setRun(current=>current?{...current,status:'running',error:undefined,decision:undefined}:current);setRetryNonce(value=>value+1)}catch(error){setApiError(apiErrorMessage(error))}finally{setRetrying(false)}}
  return <>
    <TopBar />
    <main className="container">
      <div className="run-header">
        <div>
          <div className="eyebrow">Invoice / Run {run.id.slice(0, 8)}</div>
          <h1 className="mono">{run.invoice?.invoice_number || 'Uploaded invoice'}</h1>
          <div className="muted">{run.invoice?.vendor_name} · {run.invoice?.invoice_date || 'Date unavailable'}</div>
        </div>
        <div className="run-meta">
          <VerdictBadge verdict={live ? undefined : verdict} />
          {canPreviewPolicy && <button className="button" onClick={() => setCf(true)}>Preview policy impact</button>}
        </div>
      </div>
      {apiError && <ApiErrorNotice message={apiError} />}
      <InvoiceSummary run={run} />
      {!live && !run.error && poNotMatched && <aside className="info-callout run-po-notice">
        <div><strong>No matching Purchase Order was found</strong><p>Add, review and save the corresponding PO under Procurement for invoice item, quantity and amount matching. This invoice run remains available for review.</p></div>
        <a className="button" href="/procurement">Go to Procurement</a>
      </aside>}
      {run.error && <div className="error-card"><div><strong>AI extraction unavailable</strong><p>{run.error}</p><span className="small muted">Your uploaded PDF is preserved. You can retry without uploading it again.</span></div><button className="button primary" disabled={retrying} onClick={retryExtraction}>{retrying ? 'Retrying…' : 'Retry extraction'}</button></div>}
      <section className="validation-primary card">
        <div className="card-heading">
          <div><h2>Validation results</h2><p className="muted">Checks, explanations and supporting evidence for this invoice.</p></div>
          {run.extraction_source === 'cache' && <span className="chip chip--info">Read from cache</span>}
        </div>
        <ChecksList checks={liveChecks} />
      </section>
      <div className="run-layout">
        <StageRail events={visible} running={live} />
        <section className="run-fields card">
          <div className="card-heading"><h2>Extracted fields</h2><span className="small muted">Tax and invoice data</span></div>
          <FieldGrid invoice={run.extraction || run.invoice} />
        </section>
        <section className="run-investigation card">
          <div className="card-heading"><h2>AI investigation</h2><span className="small muted">Evidence-backed trace</span></div>
          <InvestigationTrace events={visible} />
        </section>
        {verdict && <div className="run-decision"><DecisionSummary run={run} /></div>}
        <section className="run-action card">
          <h2>Recommended next action</h2>
          <ActionDraft action={run.action} />
        </section>
        <RightPanel run={{ ...run, events: visible }} tab={tab} setTab={setTab} />
      </div>
    </main>
    {cf && canPreviewPolicy && <CounterfactualSheet run={run} onClose={() => setCf(false)} />}
  </>;
}
