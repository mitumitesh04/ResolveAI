'use client';
import { useEffect, useState } from 'react';
import { apiErrorMessage, getRuns, getStats, Run } from '../../lib/api';
import { ApiErrorNotice, KpiRow, RunsTable, TopBar } from '../../components/app';

export default function Dashboard() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [stats, setStats] = useState<any>();
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    Promise.all([getRuns(), getStats()])
      .then(([runData, statsData]) => {
        if (active) {
          setRuns(runData);
          setStats(statsData);
        }
      })
      .catch(caught => { if (active) setError(apiErrorMessage(caught)); });
    return () => { active = false; };
  }, []);

  const mix = stats?.verdict_mix || {};
  const total = Math.max(1, Object.values(mix).reduce((sum: any, count: any) => sum + count, 0) as number);

  return <><TopBar/><main className="container">
    <div className="page-head"><h1 style={{fontSize:44}}>Dashboard</h1><p className="muted">A clear view of invoice decisions and exceptions.</p></div>
    {error && <ApiErrorNotice message={error} />}
    <KpiRow stats={stats} runs={runs}/>
    <section className="section"><h2>Verdict mix</h2><div className="bar" style={{margin:'18px 0'}}><span style={{width:`${(mix.APPROVE||0)/total*100}%`,background:'var(--approved)'}}/><span style={{width:`${(mix.APPROVE_WITH_NOTE||0)/total*100}%`,background:'#5b8e73'}}/><span style={{width:`${(mix.HOLD||0)/total*100}%`,background:'var(--hold)'}}/><span style={{width:`${(mix.REJECT||0)/total*100}%`,background:'var(--rejected)'}}/></div><div className="small muted">Approve {mix.APPROVE||0} · Approve with note {mix.APPROVE_WITH_NOTE||0} · Hold {mix.HOLD||0} · Return {mix.REJECT||0}</div></section>
    <section className="section"><h2>Recent runs</h2><div style={{marginTop:18}}>{runs.length ? <RunsTable runs={runs.slice(0,10)}/> : error ? null : <div className="empty">No runs yet. <a href="/">Run a sample invoice</a>.</div>}</div></section>
  </main></>;
}
