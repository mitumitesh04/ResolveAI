'use client';
import { useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import { API, getRun, retryRun, Run, Event } from '../../../lib/api';
import { ActionDraft, ChecksList, CounterfactualSheet, DecisionSummary, FieldGrid, InvestigationTrace, InvoiceSummary, RightPanel, StageRail, TopBar, VerdictBadge } from '../../../components/app';

export default function RunPage(){
  const params=useParams<{id:string}>();
  const [run,setRun]=useState<Run>();
  const [events,setEvents]=useState<Event[]>([]);
  const [tab,setTab]=useState('Invoice');
  const [cf,setCf]=useState(false);
  const [retrying,setRetrying]=useState(false);
  const [retryNonce,setRetryNonce]=useState(0);
  useEffect(()=>{
    getRun(params.id).then(r=>{setRun(r);setEvents(r.events||[])});
    const es=new EventSource(`${API}/api/runs/${params.id}/stream`);
    es.onmessage=e=>{const ev=JSON.parse(e.data);setEvents(xs=>[...xs.filter(x=>x.seq!==ev.seq),ev].sort((a,b)=>a.seq-b.seq));if(ev.type==='run_completed'||ev.type==='run_failed')getRun(params.id).then(setRun)};
    es.addEventListener('done',()=>es.close());
    return()=>es.close();
  },[params.id,retryNonce]);
  const visible=events;
  if(!run)return <><TopBar/><main className="container"><div className="page-head"><p>Loading run…</p></div></main></>;
  const live=run.status==='running'; const verdict=run.decision?.verdict; const liveChecks=run.checks?.length?run.checks:events.filter(e=>e.type==='check_result').map(e=>e.payload);
  const canPreviewPolicy = run.sample_id !== 'uploaded';
  async function retryExtraction(){setRetrying(true);try{await retryRun(params.id);setEvents([]);setRun(current=>current?{...current,status:'running',error:undefined,decision:undefined}:current);setRetryNonce(value=>value+1)}finally{setRetrying(false)}}
  return <><TopBar/><main className="container"><div className="run-header"><div><div className="eyebrow">Invoice / Run {run.id.slice(0, 8)}</div><h1 className="mono">{run.invoice?.invoice_number||'Uploaded invoice'}</h1><div className="muted">{run.invoice?.vendor_name} · {run.invoice?.invoice_date || 'Date unavailable'}</div></div><div className="run-meta"><VerdictBadge verdict={live?undefined:verdict}/>{canPreviewPolicy&&<button className="button" onClick={()=>setCf(true)}>Preview policy impact</button>}</div></div><InvoiceSummary run={run}/>{run.error&&<div className="error-card"><div><strong>AI extraction unavailable</strong><p>{run.error}</p><span className="small muted">Your uploaded PDF is preserved. You can retry without uploading it again.</span></div><button className="button primary" disabled={retrying} onClick={retryExtraction}>{retrying?'Retrying…':'Retry extraction'}</button></div>}<section className="validation-primary card"><div className="card-heading"><div><h2>Validation results</h2><p className="muted">Checks, explanations and supporting evidence for this invoice.</p></div>{run.extraction_source==='cache'&&<span className="chip">Read from cache</span>}</div><ChecksList checks={liveChecks}/></section><div className="run-layout"><StageRail events={visible} running={live}/><section><div className="card"><div className="card-heading"><h2>Extracted fields</h2><span className="small muted">Tax and invoice data</span></div><FieldGrid invoice={run.extraction||run.invoice}/></div><div className="card"><div className="card-heading"><h2>AI investigation</h2><span className="small muted">Evidence-backed trace</span></div><InvestigationTrace events={visible}/></div>{verdict&&<DecisionSummary run={run}/>}<div className="card"><h2>Recommended next action</h2><ActionDraft action={run.action}/></div></section><RightPanel run={{...run,events:visible}} tab={tab} setTab={setTab}/></div></main>{cf&&canPreviewPolicy&&<CounterfactualSheet run={run} onClose={()=>setCf(false)}/>}</>
}
