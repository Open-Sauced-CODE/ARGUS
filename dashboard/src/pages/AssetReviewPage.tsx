import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, apiJson, isLocalBackend } from '../api';
import { useWorkspaceStore } from '../store/workspaceStore';

type Observation = { source: string; record_id: string; revision: number; value: string; stale: boolean;
  followup?: string; reread_scan_id?: string | null; inspection_scope: string; observed_at: string; expires_at: string };
type Asset = { asset_key: string; resource_id: string; account_id: string; region: string; type: string;
  classifications: string[]; exposure: string; recommendation: string; intent: string[]; tag_class: string | null;
  observations: Observation[]; facts: Record<string, unknown>; review_actions?: string[] };
type Report = { rows: Asset[]; scan_id: string | null; scanned_at?: string; inserted?: number; duplicates?: number };

export function AssetReviewPage() {
  const revision = useWorkspaceStore(s => s.workspaceRevision);
  const local = isLocalBackend();
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState('');
  const [unsupported, setUnsupported] = useState(false);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setReport(null);
    setError('');
    setUnsupported(false);
    setNotice('');
    if (local) apiJson<Report>('/api/advisories', { signal: controller.signal })
      .then(setReport).catch(e => {
        if (controller.signal.aborted) return;
        if (e instanceof ApiError && e.status === 404) setUnsupported(true);
        else setError(e.message);
      });
    return () => controller.abort();
  }, [revision, local, attempt]);

  async function importEvidence(file?: File) {
    if (!file || !report?.scan_id) return;
    setError('');
    setNotice('');
    setBusy(true);
    try {
      if (file.size > 1024 * 1024) throw new Error('Choose a metadata file smaller than 1 MiB.');
      const records: unknown = JSON.parse(await file.text());
      const result = await apiJson<Report>('/api/advisories/import', {
        method: 'POST', body: { scan_id: report.scan_id, records }, label: 'Import observations'
      });
      setReport(result);
      setNotice(`Imported ${result.inserted} observations. ${result.duplicates} already recorded.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Import failed');
    } finally {
      setBusy(false);
    }
  }

  const rows = (report?.rows || []).filter(r => [r.resource_id, r.region, r.account_id, r.type, ...(r.review_actions ?? [r.recommendation])]
    .join(' ').toLowerCase().includes(filter.trim().toLowerCase()));
  return <main className="space-y-5 text-ink">
    <h1 className="font-headline text-3xl">Asset review</h1>
    {!local || unsupported ? <section className="workspace-panel p-5 space-y-3">
      <p>{unsupported
        ? 'Asset review requires a local engine with the advisory evidence endpoint.'
        : 'Open your local ARGUS workspace to review AWS observations.'}</p>
      <div className="flex flex-wrap gap-2">
        <Link className="console-btn" to="/setup">Local engine setup</Link>
        <Link className="console-btn" to="/data-security">Explore sample data review</Link>
      </div>
    </section> :
      <>
        {error && <p role="alert" className="text-garnet">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        <button type="button" className="text-peacock underline" onClick={() => setAttempt(x => x + 1)}
          disabled={busy}>Refresh evidence</button>
        {!report && !error && <p role="status">Loading asset evidence…</p>}
        {report && !report.scan_id && <p>Run a read-only AWS scan to review your assets.</p>}
        {report?.scan_id && <>
          <p>Configuration observed {report.scanned_at}. Import owner, classification or alert metadata to add context.</p>
          <label className="block">Import metadata JSON
            <input type="file" accept=".json,application/json" disabled={busy} className="block mt-1"
              onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; void importEvidence(f); }} />
          </label>
          <label className="block">Filter assets
            <input className="block border border-ink-border rounded-control p-2" value={filter}
              onChange={e => setFilter(e.target.value)} placeholder="Resource, account or review reason" />
          </label>
          <p>{rows.length} of {report.rows.length} supported assets</p>
          {rows.map(r => <details key={r.asset_key} className="rounded-panel border border-ink-border bg-paper p-4">
            <summary className="cursor-pointer"><strong>{r.resource_id}</strong> · {(r.review_actions ?? [r.recommendation]).join(' · ')}</summary>
            <div className="mt-3 space-y-2 text-sm">
              <p>{r.account_id} · {r.region || 'Region unknown'} · {r.type}</p>
              <p>Classification · {r.classifications.join(', ') || 'Unknown'} {r.tag_class && `(tag: ${r.tag_class})`}</p>
              <p>Bucket policy exposure · {r.type === 'aws_s3_bucket' ? r.exposure : 'Not applicable'}</p>
              <p>Owner access intent · {r.intent.join(', ') || 'Unknown'}</p>
              <dl>{Object.entries(r.facts).map(([k, v]) => <div key={k}><dt className="inline font-medium">{k.replace(/_/g, ' ')} · </dt>
                <dd className="inline">{v == null ? 'Unknown' : Array.isArray(v) ? (v.join(', ') || 'None recorded') : String(v)}</dd></div>)}</dl>
              {r.observations.map(o => <p key={o.source + o.record_id}>
                {o.source} · {o.value} · {o.inspection_scope} · revision {o.revision} · observed {o.observed_at}
                {o.followup && ` · ${o.followup.replace(/_/g, ' ')} ${o.reread_scan_id || ''}`}
                {o.stale ? ' · Expired' : ` · expires ${o.expires_at}`}
              </p>)}
            </div>
          </details>)}
        </>}
      </>}
  </main>;
}
