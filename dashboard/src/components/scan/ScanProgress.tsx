import React from 'react';
import { CheckCircle2, AlertTriangle, XCircle, Zap } from 'lucide-react';
import { ScanJobStatus } from '../../types';

export const STAGE_LABELS: Record<string, string> = {
  queued: 'Queued',
  auth_check: 'Step-zero iam_guard identity check',
  enumerate: 'Enumerate resources (read-only)',
  clone: 'Shallow-clone repository locally',
  parse: 'Parse Terraform',
  graph: 'Build attack graph',
  risk: 'Risk scoring (PageRank)',
  plan: 'Interdiction plan (MILP)',
  remediate: 'Airlock + T0/T1 remediation',
  gate: 'OPA verification gate',
  done: 'Done',
};

export function stagesFor(sourceType?: string): string[] {
  const tail = ['graph', 'risk', 'plan', 'remediate', 'gate', 'done'];
  switch (sourceType) {
    case 'aws':
      return ['queued', 'auth_check', 'enumerate', ...tail];
    case 'github':
      return ['queued', 'clone', 'parse', ...tail];
    case 'terraform':
    case 'tfplan':
      return ['queued', 'parse', ...tail];
    default:
      return ['queued', ...tail];
  }
}

const COUNT_LABELS: Array<[keyof ScanJobStatus['counts'], string]> = [
  ['accounts', 'accounts'],
  ['regions', 'regions'],
  ['resources', 'resources'],
  ['nodes', 'nodes'],
  ['edges', 'edges'],
  ['findings', 'findings'],
];

interface ScanProgressProps {
  status: ScanJobStatus | null;
  /** Source type used to pick the stage list when the status does not carry one yet. */
  sourceType?: string;
  tone?: 'light' | 'dark';
  /** Hide the per-stage checklist (compact panels). */
  compact?: boolean;
  title?: string;
}

/** Real progress of a local-engine scan job, driven only by /api/scan/{id}/status. */
export const ScanProgress: React.FC<ScanProgressProps> = ({
  status,
  sourceType,
  tone = 'light',
  compact = false,
  title,
}) => {
  if (!status) return null;
  const dark = tone === 'dark';
  const stages = stagesFor(status.source_type || sourceType);
  const currentIdx = Math.max(0, stages.indexOf(status.stage));
  const isDone = status.state === 'done';
  const isFailed = status.state === 'failed';
  const pct = Math.round(Math.max(0, Math.min(1, isDone ? 1 : status.progress || 0)) * 100);
  const counts = status.counts || {};
  const countParts = COUNT_LABELS.filter(
    ([k]) => typeof counts[k] === 'number' && !((k === 'accounts' || k === 'regions') && !counts[k])
  ).map(
    ([k, label]) => `${counts[k]} ${label}`
  );
  const forbidden = status.forbidden_permissions || [];
  const code = status.code || status.error_code;

  const box = dark
    ? 'p-3 bg-peacock/60 border border-contour/60 rounded-control space-y-2 text-paper'
    : isFailed
    ? 'p-3 bg-garnet/5 border border-garnet/30 rounded-xl space-y-2.5'
    : isDone
    ? 'p-3 bg-forest/10 border border-forest/30 rounded-xl space-y-2.5'
    : 'p-3 bg-peacock/5 border border-peacock/20 rounded-xl space-y-2.5';

  const headline = isDone
    ? 'Scan complete'
    : isFailed
    ? 'Scan failed'
    : `${STAGE_LABELS[status.stage] || status.stage}...`;

  return (
    <div className={box} data-testid="scan-progress" aria-live="polite">
      <div className="flex items-center justify-between gap-2">
        <div
          className={`flex items-center gap-1.5 font-semibold ${
            dark ? 'text-paper' : isFailed ? 'text-garnet' : isDone ? 'text-forest' : 'text-peacock'
          }`}
        >
          {isDone ? (
            <CheckCircle2 className="w-4 h-4 flex-shrink-0" />
          ) : isFailed ? (
            <XCircle className="w-4 h-4 flex-shrink-0" />
          ) : (
            <Zap className="w-4 h-4 animate-spin flex-shrink-0" />
          )}
          <span>{title ? `${title}: ${headline}` : headline}</span>
        </div>
        <span className={`font-mono text-[11px] font-semibold ${dark ? 'text-paper/80' : 'text-ink-muted'}`}>
          {pct}%
        </span>
      </div>

      <div className={`w-full h-1.5 rounded-full overflow-hidden ${dark ? 'bg-contour/40' : 'bg-mist'}`}>
        <div
          className={`h-full transition-all duration-500 ${isFailed ? 'bg-garnet' : isDone ? 'bg-forest' : dark ? 'bg-verdigris' : 'bg-peacock'}`}
          style={{ width: `${pct}%` }}
        />
      </div>

      {!compact && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1">
          {stages.map((stage, idx) => {
            const reached = isDone || idx < currentIdx;
            const active = !isDone && idx === currentIdx;
            return (
              <div key={stage} className="flex items-center gap-1.5 text-[11px]">
                {reached ? (
                  <CheckCircle2 className="w-3.5 h-3.5 text-forest flex-shrink-0" />
                ) : active && isFailed ? (
                  <XCircle className="w-3.5 h-3.5 text-garnet flex-shrink-0" />
                ) : active ? (
                  <span className="w-3.5 h-3.5 rounded-full border-2 border-peacock border-t-transparent animate-spin flex-shrink-0" />
                ) : (
                  <span className="w-3.5 h-3.5 rounded-full border border-ink-border flex-shrink-0" />
                )}
                <span className={reached || active ? 'text-ink font-medium' : 'text-ink-muted'}>
                  {STAGE_LABELS[stage] || stage}
                </span>
              </div>
            );
          })}
        </div>
      )}

      {countParts.length > 0 && (
        <p className={`font-mono text-[11px] ${dark ? 'text-paper/70' : 'text-ink-muted'}`}>{countParts.join(' · ')}</p>
      )}

      {status.warnings && status.warnings.length > 0 && (
        <ul className={`space-y-0.5 text-[11px] ${dark ? 'text-saffron' : 'text-saffron-dark'}`}>
          {status.warnings.map((w, i) => (
            <li key={i} className="flex items-start gap-1.5">
              <AlertTriangle className="w-3 h-3 flex-shrink-0 mt-0.5" />
              <span>{w}</span>
            </li>
          ))}
        </ul>
      )}

      {isFailed && status.error && (
        <div className={`text-[11.5px] ${dark ? 'text-paper' : 'text-garnet'} space-y-1.5`}>
          <p className="font-medium">
            {code === 'IAM_GUARD_BLOCKED' ? 'Blocked by iam_guard: ' : ''}
            {status.error}
          </p>
          {forbidden.length > 0 && (
            <div className="space-y-1">
              <p className={dark ? 'text-paper/70' : 'text-ink-muted'}>
                This identity has data-plane permissions ARGUS refuses to use. Scan with a read-only role instead
                (see the Scanner role helper):
              </p>
              <div className="flex flex-wrap gap-1">
                {forbidden.map((perm) => (
                  <span
                    key={perm}
                    className="px-1.5 py-0.5 rounded font-mono text-[10px] bg-garnet/10 text-garnet border border-garnet/30"
                  >
                    {perm}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
