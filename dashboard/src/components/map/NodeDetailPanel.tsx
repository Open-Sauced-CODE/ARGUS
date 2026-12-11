import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { iamNodes, iamEdges, NodeKind, EdgeType, NodeMark } from '../../types';
import { X, AlertTriangle, Shield, KeyRound, Database, FileText, User } from 'lucide-react';
import { getNodeMarksApi, setNodeMarksApi } from '../../api';
import { useScanJob } from '../scan/useScanJob';
import { ScanProgress } from '../scan/ScanProgress';

// ---- Risk helpers ----
function riskColor(risk: number): string {
  if (risk >= 90) return '#BE3144';
  if (risk >= 70) return '#E2992A';
  return '#2E9C82';
}
function riskLabel(risk: number): string {
  if (risk >= 90) return 'Critical';
  if (risk >= 70) return 'High';
  if (risk >= 40) return 'Medium';
  return 'Low';
}

// ---- Kind display ----
const KIND_LABELS: Record<NodeKind, string> = {
  user:   'IAM user',
  role:   'IAM role',
  key:    'Access key',
  sg:     'Security group',
  bucket: 'S3 bucket',
  stmt:   'Policy statement',
  admin:  'Admin identity',
};

const KindIcon: React.FC<{ kind: NodeKind; className?: string }> = ({ kind, className = 'w-4 h-4' }) => {
  const props = { strokeWidth: 1.5, className };
  switch (kind) {
    case 'user':   return <User {...props} />;
    case 'role':   return <Shield {...props} />;
    case 'key':    return <KeyRound {...props} />;
    case 'sg':     return <Shield {...props} />;
    case 'bucket': return <Database {...props} />;
    case 'stmt':   return <FileText {...props} />;
    default:       return <AlertTriangle {...props} />;
  }
};

// ---- Edge type labels ----
const ETYPE_LABELS: Record<EdgeType, string> = {
  CAN_ESCALATE: 'Can escalate',
  DIRECT_ADMIN: 'Direct admin',
  CAN_ACCESS:   'Can access',
  RULE_TO_SG:   'Rule → security group',
  USES_KEY:     'Uses key',
  CAN_ASSUME:   'Can assume role',
};

interface NodeDetailPanelProps {
  node: iamNodes;
  allEdges: iamEdges[];
  allNodes: iamNodes[];
  onClose: () => void;
  onSelectNode: (id: string) => void;
  /** Local engine: allow marking crown jewels / entry points (persisted + re-scan). */
  localMode?: boolean;
}

type TriValue = boolean | null;

const TriStateToggle: React.FC<{
  label: string;
  value: TriValue;
  effective: boolean;
  disabled?: boolean;
  onChange: (v: TriValue) => void;
}> = ({ label, value, effective, disabled, onChange }) => {
  const options: Array<{ v: TriValue; text: string; title: string }> = [
    { v: null, text: 'Auto', title: 'Let ARGUS decide from tags and topology' },
    { v: true, text: 'Yes', title: `Mark as ${label.toLowerCase()}` },
    { v: false, text: 'No', title: `Never treat as ${label.toLowerCase()}` },
  ];
  const stateText =
    value === null
      ? `${effective ? 'Yes' : 'No'} (automatic)`
      : `${value ? 'Yes' : 'No'} (marked by you)`;
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <span className="text-ink-muted text-[12px]">Mark as {label.toLowerCase()}</span>
        <span className="text-[11px] text-ink-muted">{stateText}</span>
      </div>
      <div className="inline-flex rounded-control border border-ink-border/60 overflow-hidden" role="group" aria-label={`Mark as ${label}`}>
        {options.map((o) => {
          const active = value === o.v;
          return (
            <button
              key={String(o.v)}
              type="button"
              title={o.title}
              disabled={disabled}
              aria-pressed={active}
              onClick={() => !active && onChange(o.v)}
              className={`px-2.5 py-0.5 text-[11px] transition-colors disabled:opacity-50 ${
                active ? 'bg-peacock/10 text-peacock font-semibold' : 'text-ink-muted hover:text-ink hover:bg-mist/70'
              }`}
            >
              {o.text}
            </button>
          );
        })}
      </div>
    </div>
  );
};

export const NodeDetailPanel: React.FC<NodeDetailPanelProps> = ({
  node,
  allEdges,
  allNodes,
  onClose,
  onSelectNode,
  localMode = false,
}) => {
  const [mark, setMark] = useState<NodeMark | null>(null);
  const [markError, setMarkError] = useState<string | null>(null);
  const [marksUnavailable, setMarksUnavailable] = useState(false);
  const [savingMark, setSavingMark] = useState(false);
  const [markNote, setMarkNote] = useState<string | null>(null);
  const rescan = useScanJob();

  useEffect(() => {
    if (!localMode) return;
    let cancelled = false;
    setMarkError(null);
    setMarkNote(null);
    getNodeMarksApi()
      .then((all) => {
        if (cancelled) return;
        setMarksUnavailable(false);
        setMark(all[node.id] ?? { crown_jewel: null, entry: null });
      })
      .catch((err: any) => {
        if (cancelled) return;
        setMarksUnavailable(true);
        setMark({ crown_jewel: null, entry: null });
        setMarkError(err?.message || 'Node marks are unavailable on this engine.');
      });
    return () => {
      cancelled = true;
    };
  }, [node.id, localMode]);

  const handleMarkChange = async (field: 'crown_jewel' | 'entry', value: TriValue) => {
    const current = mark ?? { crown_jewel: null, entry: null };
    const next: NodeMark = { ...current, [field]: value };
    setSavingMark(true);
    setMarkError(null);
    setMarkNote(null);
    try {
      const res = await setNodeMarksApi(node.id, next);
      setMark(res?.marks?.[node.id] ?? next);
      if (!res?.rescan_scan_id && res?.message) setMarkNote(res.message);
      if (res?.rescan_scan_id) {
        await rescan.follow(res.rescan_scan_id);
      }
    } catch (err: any) {
      setMarkError(err?.message || 'Could not save the mark.');
    } finally {
      setSavingMark(false);
    }
  };

  const nodeMap = React.useMemo(() => {
    const m = new Map<string, iamNodes>();
    allNodes.forEach((n) => m.set(n.id, n));
    return m;
  }, [allNodes]);

  const incoming = allEdges.filter((e) => e.target === node.id);
  const outgoing = allEdges.filter((e) => e.source === node.id);

  const rc = riskColor(node.risk);

  return (
    <aside
      className="graph-node-panel flex flex-col overflow-hidden text-[13px]"
      role="complementary"
      aria-label={`Node detail: ${node.label}`}
    >
      {/* Header */}
      <div className="flex items-start justify-between px-4 py-3 border-b border-ink-border/50">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="text-ink-muted flex-shrink-0">
            <KindIcon kind={node.kind} className="w-4 h-4" />
          </span>
          <div className="min-w-0">
            <p className="font-medium text-[14px] truncate text-ink">{node.label}</p>
            <p className="text-[11px] text-ink-muted mt-0.5">
              {KIND_LABELS[node.kind] ?? node.kind}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close node detail panel"
          className="text-ink-muted hover:text-ink transition-colors flex-shrink-0 ml-2 mt-0.5"
        >
          <X strokeWidth={1.5} className="w-4 h-4" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-3 space-y-4 text-[13px]">
        {/* Badges */}
        <div className="flex flex-wrap gap-1.5">
          {node.isEntry && (
            <span className="px-2 py-0.5 rounded-control text-[11px] font-medium border border-garnet/60 text-garnet bg-garnet/10">
              Entry point
            </span>
          )}
          {node.isCrownJewel && (
            <span className="px-2 py-0.5 rounded-control text-[11px] font-medium border border-brass/60 text-brass bg-brass/10">
              Crown jewel
            </span>
          )}
        </div>

        {/* Local engine: mark crown jewel / entry point (persisted, triggers a re-scan) */}
        {localMode && (
          <div className="space-y-2.5 pb-1" data-testid="node-marks">
            <TriStateToggle
              label="Crown jewel"
              value={mark?.crown_jewel ?? null}
              effective={Boolean(node.isCrownJewel)}
              disabled={savingMark || rescan.running || marksUnavailable || !mark}
              onChange={(v) => handleMarkChange('crown_jewel', v)}
            />
            <TriStateToggle
              label="Entry point"
              value={mark?.entry ?? null}
              effective={Boolean(node.isEntry)}
              disabled={savingMark || rescan.running || marksUnavailable || !mark}
              onChange={(v) => handleMarkChange('entry', v)}
            />
            {savingMark && !rescan.status && <p className="text-[11px] text-ink-muted">Saving mark...</p>}
            {rescan.status && (
              <ScanProgress status={rescan.status} tone="dark" compact title="Re-scan" />
            )}
            {markNote && <p className="text-[11px] text-ink-muted">{markNote}</p>}
            {markError && <p className="text-[11px] text-garnet">{markError}</p>}
          </div>
        )}

        {/* Risk score */}
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-ink-muted">Risk score</span>
            <span className="font-tabular font-semibold" style={{ color: rc }}>
              {node.risk} / 100
            </span>
          </div>
          <div className="h-1.5 rounded-full bg-mist overflow-hidden">
            <div
              className="h-full rounded-full transition-all duration-500"
              style={{ width: `${node.risk}%`, background: rc }}
            />
          </div>
          <p className="text-[11px] mt-1" style={{ color: rc }}>
            {riskLabel(node.risk)}
          </p>
        </div>

        {/* ARN / ID */}
        <div>
          <p className="text-ink-muted text-[11px] mb-1">Resource ID</p>
          <p className="font-mono text-[11px] text-ink break-all leading-relaxed">{node.id}</p>
        </div>

        {/* Incoming edges */}
        {incoming.length > 0 && (
          <div>
            <p className="text-ink-muted text-[11px] mb-2">
              Incoming edges ({incoming.length})
            </p>
            <div className="space-y-1.5">
              {incoming.map((e) => {
                const src = nodeMap.get(e.source);
                return (
                  <button
                    key={e.source + '->' + e.target}
                    type="button"
                    onClick={() => onSelectNode(e.source)}
                    className="w-full text-left flex items-start gap-2 p-2 rounded-control hover:bg-mist/70 transition-colors group"
                  >
                    <span className="text-ink-muted mt-0.5 flex-shrink-0">←</span>
                    <div className="min-w-0">
                      <p className="text-ink group-hover:text-peacock truncate text-[12px] font-medium">
                        {src?.label ?? e.source}
                      </p>
                      <p className="text-ink-muted text-[11px]">
                        {ETYPE_LABELS[e.etype] ?? e.etype}
                        <span className="ml-1.5 font-mono">p={e.p.toFixed(2)}</span>
                      </p>
                    </div>
                    {e.isAttackPath && (
                      <span className="flex-shrink-0 w-1.5 h-1.5 rounded-full bg-garnet mt-1" title="Attack path" />
                    )}
                    {e.isInterdicted && (
                      <span className="flex-shrink-0 text-[10px] text-garnet mt-0.5" title="Interdicted">✂</span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Outgoing edges */}
        {outgoing.length > 0 && (
          <div>
            <p className="text-ink-muted text-[11px] mb-2">
              Outgoing edges ({outgoing.length})
            </p>
            <div className="space-y-1.5">
              {outgoing.map((e) => {
                const tgt = nodeMap.get(e.target);
                return (
                  <button
                    key={e.source + '->' + e.target}
                    type="button"
                    onClick={() => onSelectNode(e.target)}
                    className="w-full text-left flex items-start gap-2 p-2 rounded-control hover:bg-mist/70 transition-colors group"
                  >
                    <span className="text-ink-muted mt-0.5 flex-shrink-0">→</span>
                    <div className="min-w-0">
                      <p className="text-ink group-hover:text-peacock truncate text-[12px] font-medium">
                        {tgt?.label ?? e.target}
                      </p>
                      <p className="text-ink-muted text-[11px]">
                        {ETYPE_LABELS[e.etype] ?? e.etype}
                        <span className="ml-1.5 font-mono">p={e.p.toFixed(2)}</span>
                      </p>
                    </div>
                    {e.isAttackPath && (
                      <span className="flex-shrink-0 w-1.5 h-1.5 rounded-full bg-garnet mt-1" title="Attack path" />
                    )}
                    {e.isInterdicted && (
                      <span className="flex-shrink-0 text-[10px] text-garnet mt-0.5" title="Interdicted">✂</span>
                    )}
                    {e.residual && (
                      <span className="flex-shrink-0 w-1.5 h-1.5 rounded-full mt-1" style={{ background: '#268575' }} title="Residual path" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="px-4 py-2.5 border-t border-ink-border/40 text-[11px] text-ink-muted font-mono flex items-center justify-between gap-2">
        <span>{incoming.length} in · {outgoing.length} out</span>
        {localMode && (
          <div className="flex items-center gap-2 font-sans">
            <Link to={`/inventory?q=${encodeURIComponent(node.label)}`} className="text-peacock hover:underline font-medium">
              Inventory
            </Link>
            <Link to="/workflows" className="text-peacock hover:underline font-medium">
              Workflows
            </Link>
          </div>
        )}
      </div>
    </aside>
  );
};

