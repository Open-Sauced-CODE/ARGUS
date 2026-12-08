import React from 'react';

interface DiffViewerProps {
  diff?: {
    before: string;
    after: string;
  };
  isEscalated?: boolean;
}

type Kind = 'same' | 'removed' | 'added';

/** Drop a diff marker the source text may already carry ("+ x", "- x"), keeping indentation after it. */
function stripMarker(line: string): string {
  const m = line.match(/^([+-])(\s?)(.*)$/);
  if (!m) return line;
  // "-1" or "+5" style values are content, not markers.
  if (!m[2] && /^\d/.test(m[3])) return line;
  return m[3];
}

function classify(lines: string[], other: Set<string>, changed: Kind): { text: string; kind: Kind }[] {
  return lines.map((text) => ({ text, kind: other.has(text.trim()) ? 'same' : changed }));
}

export const DiffViewer: React.FC<DiffViewerProps> = ({ diff, isEscalated }) => {
  if (isEscalated || !diff) {
    return (
      <div className="py-4 px-3 bg-mist/50 border border-ink-border/60 rounded-control text-[13px] text-ink-muted">
        <p>
          No automated patch: this finding was escalated to a security architect. The verification gate did not
          accept a machine-generated fix, so a human decides the change.
        </p>
      </div>
    );
  }

  const before = diff.before.replace(/\s+$/, '').split('\n').map(stripMarker);
  const after = diff.after.replace(/\s+$/, '').split('\n').map(stripMarker);
  const beforeSet = new Set(before.map((l) => l.trim()));
  const afterSet = new Set(after.map((l) => l.trim()));
  const left = classify(before, afterSet, 'removed');
  const right = classify(after, beforeSet, 'added');
  const removed = left.filter((l) => l.kind === 'removed').length;
  const added = right.filter((l) => l.kind === 'added').length;

  const row = (l: { text: string; kind: Kind }, idx: number, side: 'b' | 'a') => {
    const tone =
      l.kind === 'removed'
        ? 'bg-garnet/10 text-ink'
        : l.kind === 'added'
        ? 'bg-verdigris/10 text-ink'
        : 'text-ink-muted';
    const marker = l.kind === 'removed' ? '-' : l.kind === 'added' ? '+' : ' ';
    const markerTone = l.kind === 'removed' ? 'text-garnet' : 'text-verdigris';
    return (
      <div key={`${side}-${idx}`} className={`flex items-start gap-2 px-1.5 py-0.5 rounded ${tone}`}>
        <span className={`select-none font-bold w-2 flex-shrink-0 ${markerTone}`} aria-hidden="true">
          {marker}
        </span>
        <span className="break-all whitespace-pre-wrap">{l.text || ' '}</span>
      </div>
    );
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-[12px] font-mono text-ink-faint">
        <span>Remediation diff (Terraform / HCL)</span>
        <span>
          <span className="text-verdigris">+{added}</span> <span className="text-garnet">-{removed}</span>
        </span>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12.5px] font-mono overflow-x-auto">
        <div className="space-y-1 min-w-0">
          <div className="text-[11px] uppercase tracking-wider text-garnet font-sans font-medium px-1">
            Before (current state)
          </div>
          <div className="bg-paper border border-ink-border/70 rounded-control p-3 space-y-0.5">
            {left.map((l, i) => row(l, i, 'b'))}
          </div>
        </div>

        <div className="space-y-1 min-w-0">
          <div className="text-[11px] uppercase tracking-wider text-verdigris font-sans font-medium px-1">
            After (proposed state)
          </div>
          <div className="bg-paper border border-ink-border/70 rounded-control p-3 space-y-0.5">
            {right.map((l, i) => row(l, i, 'a'))}
          </div>
        </div>
      </div>
    </div>
  );
};
