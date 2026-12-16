'use client';
import { useEffect, useState } from 'react';
import { apiErrorMessage, getRuns, Run } from '../../lib/api';
import { ApiErrorNotice, RunsTable, TopBar } from '../../components/app';

export default function Runs() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    getRuns()
      .then(result => { if (active) setRuns(result); })
      .catch(caught => { if (active) setError(apiErrorMessage(caught)); });
    return () => { active = false; };
  }, []);

  const visible = runs.filter(run =>
    (!filter || run.decision?.verdict === filter) &&
    (!q || JSON.stringify(run).toLowerCase().includes(q.toLowerCase()))
  );

  return <><TopBar/><main className="container">
    <div className="page-head"><h1 style={{fontSize:44}}>Runs</h1><p className="muted">Every invoice run, with its decision and evidence trail.</p></div>
    {error && <ApiErrorNotice message={error} />}
    <div className="toolbar"><input className="input" placeholder="Search invoice or vendor" value={q} onChange={event => setQ(event.target.value)}/><select className="select" value={filter} onChange={event => setFilter(event.target.value)}><option value="">All verdicts</option><option value="APPROVE">Approve</option><option value="APPROVE_WITH_NOTE">Approve with note</option><option value="HOLD">Hold for review</option><option value="REJECT">Return to vendor</option></select></div>
    {visible.length ? <RunsTable runs={visible}/> : error ? null : <div className="empty"><h3>No runs yet</h3><p className="muted">Upload an invoice or run a sample.</p><a className="button primary" href="/">Run a sample</a></div>}
  </main></>;
}
