'use client';

import { useEffect, useState } from 'react';
import { ArrowRight, Download, Pause, Play } from 'lucide-react';
import { apiErrorMessage, getSamples, Sample, uploadRun } from '../lib/api';
import { ApiErrorNotice, Dropzone, SampleList, TopBar, ServerWakeBanner } from '../components/app';
import { taxInclusiveFixture } from '../lib/fixtures/tax-inclusive';
import { useRouter } from 'next/navigation';

const SAMPLE_ZIP = '/seed-files/ResolveAI_Sample_Invoices.zip';

export default function Home() {
  const [samples, setSamples] = useState<Sample[]>([]);
  const [samplesError, setSamplesError] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [preview, setPreview] = useState(1);
  const [paused, setPaused] = useState(false);
  const router = useRouter();

  useEffect(() => { getSamples().then(setSamples).catch(error => setSamplesError(apiErrorMessage(error))); }, []);
  useEffect(() => {
    if (paused) return;
    const id = setInterval(() => setPreview(i => (i + 1) % (taxInclusiveFixture.length + 1)), 1800);
    return () => clearInterval(id);
  }, [paused]);

  async function upload(file: File) {
    setUploadError('');
    try {
      const result = await uploadRun(file);
      router.push(`/runs/${result.run_id}`);
    } catch (error) {
      setUploadError(apiErrorMessage(error));
    }
  }

  return <>
    <TopBar />
    <ServerWakeBanner />
    <main className="container">
      <section className="hero">
        <div>
          <h1>Invoice exceptions, <em>investigated.</em></h1>
          <p className="lede">ResolveAI checks every invoice against your purchase orders and billing history. When something doesn&apos;t match, it finds out why, shows you the records, and drafts the fix. Your policy makes the final call.</p>
          <div className="hero-actions">
            <button className="button primary" onClick={() => document.getElementById('home-upload')?.scrollIntoView({ behavior: 'smooth' })}>Upload invoice</button>
            <button className="button" onClick={() => document.getElementById('samples')?.scrollIntoView({ behavior: 'smooth' })}>Run a sample</button>
          </div>
        </div>
        <div className="preview">
          <div className="preview-head">
            <div><strong>Live investigation</strong><div className="small muted">Tax-inclusive presentation</div></div>
            <button className="button" onClick={() => setPaused(!paused)}>{paused ? <Play size={15} /> : <Pause size={15} />} {paused ? 'Play' : 'Pause'}</button>
          </div>
          <div className="trace">{taxInclusiveFixture.slice(0, preview).map((step, index) => <div className="trace-row" key={index}>
            <div className="trace-tool">{step.tool}</div>
            {step.purpose && <div className="trace-purpose">{step.purpose}</div>}
            <div className="trace-result">{step.result}<span className="chips">{step.evidence.map(item => <span className="chip" key={item}>{item}</span>)}</span></div>
          </div>)}</div>
          {preview === taxInclusiveFixture.length && <p className="small approved">Approve with note. Request a separate IGST line.</p>}
        </div>
      </section>

      <section id="home-upload" className="section">
        <div className="section-head"><div><h2>Upload an invoice</h2><p className="muted">PDF only. The run view will show every stage as it happens.</p></div></div>
        <aside className="info-callout upload-po-note">
          <div><strong>Before uploading an invoice</strong><p>Make sure the corresponding Purchase Order has been uploaded, reviewed and saved under Procurement. ResolveAI uses the saved PO to match invoice items, quantities and amounts. You can still upload without one; PO matching may then be unavailable for that run.</p></div>
          <a className="button" href="/procurement">Go to Procurement</a>
        </aside>
        <Dropzone onFile={upload} />
        {uploadError && <ApiErrorNotice message={uploadError} />}
        <div className="upload-actions">
          <button className="text-action" onClick={() => document.getElementById('samples')?.scrollIntoView({ behavior: 'smooth' })}>Use demo rules <ArrowRight size={16} /></button>
          <a className="text-action" href={SAMPLE_ZIP} download="ResolveAI_Sample_Invoices.zip">Seed files <Download size={16} /></a>
        </div>
      </section>

      <section id="samples" className="section">
        <div className="section-head"><div><h2>Run a sample invoice</h2><p className="muted">Five scenarios that show how ResolveAI handles exceptions.</p></div></div>
        {samplesError && <ApiErrorNotice message={samplesError} />}
        <SampleList samples={samples} />
      </section>
      <section className="section"><div className="principles">
        <div className="principle"><strong>Code checks</strong><span className="muted">Deterministic rules compare the invoice with the PO and ledger.</span></div>
        <div className="principle"><strong>Agent investigates</strong><span className="muted">Read-only tools retrieve the records behind an exception.</span></div>
        <div className="principle"><strong>Policy decides</strong><span className="muted">A pure policy function makes the final verdict.</span></div>
      </div></section>
      <footer className="footer">ResolveAI · auditable invoice decisions</footer>
    </main>
  </>;
}
