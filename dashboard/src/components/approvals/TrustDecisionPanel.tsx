import React from 'react';
import { ShieldAlert } from 'lucide-react';
import { iamFindings } from '../../types';

export const UNCERTIFIED_BANNER = 'Autonomous Apply: Disabled (Awaiting Certification)';

const CHECKS: Array<[string, string]> = [
  ['a_rule_silent', '(a) Policy: rule silent, no new violation'],
  ['b_graph_risk', '(b) Attack-graph risk not up anywhere'],
  ['c_intent', '(c) Intent: no deletion, no access change'],
  ['d_graph_principal', '(d) No principal outside the graph'],
];

const ACTION_LABEL: Record<string, string> = {
  auto_apply: 'Auto-apply',
  human_review: 'Human review',
  reject: 'Rejected by the gate',
};

function checkMark(v: boolean | null | undefined): { mark: string; cls: string; label: string } {
  if (v === true) return { mark: '✓', cls: 'text-verdigris', label: 'passed' };
  if (v === false) return { mark: '✕', cls: 'text-garnet', label: 'failed' };
  return { mark: '–', cls: 'text-ink-faint', label: 'not run' };
}

/** Phase 7 console: the M2 decision behind a finding (handoff: p_hat, threshold_used, action, top_contributors). */
export const TrustDecisionPanel: React.FC<{ finding: iamFindings }> = ({ finding }) => {
  const autonomyOff = finding.autonomy !== 'ON';
  const p = typeof finding.m2_confidence === 'number' ? finding.m2_confidence : null;
  const checks = finding.gate_checks || null;
  const risk = finding.risk_delta;

  return (
    <section className="space-y-3" aria-label="Trust decision">
      {autonomyOff && (
        <div
          role="status"
          className="flex items-start gap-2 p-2.5 rounded-control border border-saffron/40 bg-saffron/10 text-[12.5px] text-ink"
        >
          <ShieldAlert className="w-4 h-4 mt-0.5 flex-shrink-0 text-saffron-dark" aria-hidden="true" />
          <span className="font-medium">{UNCERTIFIED_BANNER}</span>
        </div>
      )}

      <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-[12.5px]">
        <dt className="text-ink-faint font-mono uppercase text-[11px]">Decision</dt>
        <dd className="text-ink font-medium">{ACTION_LABEL[finding.decision || ''] || finding.decision || 'n/a'}</dd>
        <dt className="text-ink-faint font-mono uppercase text-[11px]">p&#770; (M2)</dt>
        <dd className="font-mono text-ink">{p === null ? 'n/a' : p.toFixed(3)}</dd>
        <dt className="text-ink-faint font-mono uppercase text-[11px]">Threshold used</dt>
        <dd className="font-mono text-ink">
          {typeof finding.threshold_used === 'number' ? finding.threshold_used.toFixed(3) : 'none (uncertified)'}
        </dd>
        <dt className="text-ink-faint font-mono uppercase text-[11px]">Drift breaker</dt>
        <dd className="font-mono text-ink">{finding.breaker_state || 'n/a'}</dd>
      </dl>

      {finding.decision_reasons && finding.decision_reasons.length > 0 && (
        <ul className="text-[12px] text-ink-muted list-disc pl-4 space-y-0.5">
          {finding.decision_reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}

      {checks && (
        <div>
          <p className="text-[11px] uppercase font-mono text-ink-faint mb-1">Verification gate</p>
          <ul className="text-[12px] space-y-0.5">
            {CHECKS.map(([key, label]) => {
              const c = checkMark(checks[key]);
              return (
                <li key={key} className="flex items-center gap-2">
                  <span className={`font-mono w-3 ${c.cls}`} aria-hidden="true">{c.mark}</span>
                  <span className="text-ink">{label}</span>
                  <span className="sr-only">{c.label}</span>
                </li>
              );
            })}
          </ul>
          {risk && risk.status && (
            <p className="text-[12px] text-ink-muted mt-1">
              Risk on {risk.target || 'target'}: <span className="font-mono">{risk.status}</span>
              {typeof risk.before === 'number' && typeof risk.after === 'number' && (
                <span className="font-mono"> ({risk.before.toFixed(4)} &rarr; {risk.after.toFixed(4)})</span>
              )}
            </p>
          )}
        </div>
      )}

      {finding.top_contributors && finding.top_contributors.length > 0 && (
        <div>
          <p className="text-[11px] uppercase font-mono text-ink-faint mb-1">Why M2 scored it this way</p>
          <ul className="text-[12px] space-y-0.5">
            {finding.top_contributors.map((c) => (
              <li key={c.feature} className="flex gap-2">
                <span className={`font-mono w-4 ${c.contribution >= 0 ? 'text-verdigris' : 'text-garnet'}`}>
                  {c.contribution >= 0 ? '+' : '−'}
                </span>
                <span className="text-ink">{c.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
};
