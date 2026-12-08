import React, { useState } from 'react';
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, MinusCircle, XCircle } from 'lucide-react';
import { ScanCoverage } from '../../types';

const STATE_STYLE: Record<string, { label: string; cls: string; Icon: React.ElementType }> = {
  complete: { label: 'Read in full', cls: 'text-verdigris', Icon: CheckCircle2 },
  partial: { label: 'Partly read', cls: 'text-saffron-dark', Icon: AlertTriangle },
  unreadable: { label: 'Could not read', cls: 'text-garnet', Icon: XCircle },
  out_of_scope: { label: 'Not in scope', cls: 'text-ink-faint', Icon: MinusCircle },
};

const OVERALL_TEXT: Record<string, string> = {
  complete: 'Everything this scan set out to read was read.',
  partial:
    'Some reads failed. Findings on those resources stay open after a re-scan, because a missing finding there is not evidence of a fix.',
  unreadable: 'The scan could not read its sources. Nothing it reports as absent counts as fixed.',
};

function StateCell({ state }: { state: string }) {
  const s = STATE_STYLE[state] || { label: state, cls: 'text-ink-muted', Icon: MinusCircle };
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap ${s.cls}`}>
      <s.Icon className="w-3.5 h-3.5" />
      <span>{s.label}</span>
    </span>
  );
}

function evidenceText(collector: string, ev: Record<string, any> | undefined): string | null {
  if (!ev) return null;
  if (collector === 'cloudtrail') {
    const parts: string[] = [];
    const nTrails = Array.isArray(ev.trails) ? ev.trails.length : typeof ev.trails === 'number' ? ev.trails : null;
    if (nTrails != null) parts.push(`${nTrails} trail${nTrails === 1 ? '' : 's'}`);
    if (ev.any_trail_logging != null) parts.push(ev.any_trail_logging ? 'a trail is logging' : 'no trail is logging');
    if (ev.multi_region_trail_logging != null)
      parts.push(ev.multi_region_trail_logging ? 'multi-region trail logging' : 'no multi-region trail logging');
    if (Array.isArray(ev.not_evaluated) && ev.not_evaluated.length) parts.push(`not evaluated: ${ev.not_evaluated.join(', ')}`);
    return parts.join('; ') || null;
  }
  if (collector === 'guardduty') {
    const parts: string[] = [];
    const enabled = ev.detector_enabled ?? ev.enabled;
    if (enabled != null) parts.push(enabled ? 'detector enabled' : 'no enabled detector');
    if (Array.isArray(ev.not_evaluated) && ev.not_evaluated.length) parts.push(`not evaluated: ${ev.not_evaluated.join(', ')}`);
    return parts.join('; ') || null;
  }
  if (collector === 's3' && 'account_block_public_access' in ev) {
    const bpa = ev.account_block_public_access;
    if (bpa == null) return 'account-level Block Public Access could not be read';
    const on = Object.entries(bpa).filter(([, v]) => v).map(([k]) => k.replace(/_/g, ' '));
    return on.length ? `account Block Public Access: ${on.join(', ')}` : 'account Block Public Access: all off';
  }
  return null;
}

/** What a scan was able to read: per account / region / collector, IaC files, and resource-level gaps. */
export const CoverageTable: React.FC<{ coverage: ScanCoverage }> = ({ coverage }) => {
  const [showGaps, setShowGaps] = useState(false);
  const collectors = coverage.collectors || [];
  const files = coverage.files || [];
  const gaps = coverage.gaps || [];
  const skipped = coverage.skipped_targets || [];
  const unevaluated: string[] = coverage.scope?.unevaluated_policies || [];

  return (
    <section className="space-y-3" aria-label="Scan coverage" data-testid="scan-coverage">
      <div className="flex flex-wrap items-baseline justify-between gap-2 pb-2 border-b border-ink-border">
        <h2 className="font-headline text-2xl text-ink font-medium">What the last scan could read</h2>
        <StateCell state={coverage.overall} />
      </div>
      <p className="text-[12.5px] text-ink-muted max-w-3xl">{OVERALL_TEXT[coverage.overall] || ''}</p>

      {skipped.length > 0 && (
        <div className="p-3 bg-garnet/5 border border-garnet/30 rounded-control text-[12.5px] text-ink space-y-1">
          {skipped.map((s, i) => (
            <div key={i}>
              Target <span className="font-mono">{s.target}</span> was skipped: {s.reason}
            </div>
          ))}
        </div>
      )}

      {collectors.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead>
              <tr className="text-[12px] text-ink-faint border-b border-ink-border">
                <th className="py-2 pr-3 font-normal">Collector</th>
                <th className="py-2 pr-3 font-normal">Account</th>
                <th className="py-2 pr-3 font-normal">Region</th>
                <th className="py-2 pr-3 font-normal">State</th>
                <th className="py-2 pr-3 font-normal text-right">Resources</th>
                <th className="py-2 font-normal">Detail</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-border/50 text-[12.5px]">
              {collectors.map((c) => {
                const ev = evidenceText(c.collector, c.evidence);
                return (
                  <tr key={`${c.account_id}/${c.region}/${c.collector}`} className="align-top">
                    <td className="py-2 pr-3 text-ink">{c.label}</td>
                    <td className="py-2 pr-3 font-mono text-[12px] text-ink-muted">{c.account_id}</td>
                    <td className="py-2 pr-3 font-mono text-[12px] text-ink-muted">{c.region}</td>
                    <td className="py-2 pr-3">
                      <StateCell state={c.state} />
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums text-ink-muted">{c.resources ?? '—'}</td>
                    <td className="py-2 text-ink-muted">
                      {[c.detail, ev].filter(Boolean).join('; ') || '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {files.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead>
              <tr className="text-[12px] text-ink-faint border-b border-ink-border">
                <th className="py-2 pr-3 font-normal">File</th>
                <th className="py-2 pr-3 font-normal">State</th>
                <th className="py-2 font-normal">Detail</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-border/50 text-[12.5px]">
              {files.map((f) => (
                <tr key={f.path}>
                  <td className="py-2 pr-3 font-mono text-[12px] text-ink">{f.path}</td>
                  <td className="py-2 pr-3">
                    <StateCell state={f.state} />
                  </td>
                  <td className="py-2 text-ink-muted">{f.detail || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {unevaluated.length > 0 && (
        <p className="text-[12.5px] text-ink">
          {unevaluated.length} policy document{unevaluated.length === 1 ? ' is' : 's are'} only known after apply and
          {unevaluated.length === 1 ? ' was' : ' were'} not evaluated: <span className="font-mono">{unevaluated.join(', ')}</span>.
        </p>
      )}

      {gaps.length > 0 && (
        <div className="space-y-1.5">
          <button
            type="button"
            onClick={() => setShowGaps((v) => !v)}
            className="inline-flex items-center gap-1 text-[12.5px] font-medium text-peacock hover:underline"
            aria-expanded={showGaps}
          >
            {showGaps ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            <span>
              {gaps.length} resource-level read{gaps.length === 1 ? '' : 's'} failed
            </span>
          </button>
          {showGaps && (
            <ul className="divide-y divide-ink-border/50 text-[12px]">
              {gaps.map((g, i) => (
                <li key={i} className="py-1.5 flex flex-wrap gap-x-3 gap-y-0.5">
                  <span className="font-mono text-ink">{g.resource_id}</span>
                  <span className="text-ink-muted">
                    {g.operation} ({g.error})
                  </span>
                  {g.controls?.length > 0 && <span className="text-ink-faint">unknown: {g.controls.join(', ')}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
};
