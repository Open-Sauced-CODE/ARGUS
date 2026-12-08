import React, { useEffect, useState } from 'react';
import { useWorkspaceStore } from '../../store/workspaceStore';
import { timeAgo } from '../../api';

const SOURCE_LABELS: Record<string, string> = {
  terraform: 'Terraform',
  tfplan: 'Terraform plan',
  github: 'GitHub',
  aws: 'AWS',
};

function shortTarget(target: string | undefined, sourceType?: string, accountIds?: string[]): string {
  if (sourceType === 'aws' && accountIds && accountIds.length > 0) {
    return accountIds.length === 1 ? `AWS ${accountIds[0]}` : `AWS ${accountIds.length} accounts`;
  }
  if (!target) return SOURCE_LABELS[sourceType || ''] || 'scan';
  const cleaned = target.replace(/[\\/]+$/, '');
  const parts = cleaned.split(/[\\/]/);
  const tail = parts.slice(-2).join('/');
  return tail.length > 34 ? `...${tail.slice(-32)}` : tail;
}

/**
 * Honest provenance of the data on screen: live scan, sample data on the local engine,
 * the public showcase sample, or bundled offline demo data when no API answered.
 */
export const DataSourcePill: React.FC = () => {
  const { dataOrigin, dataSource, lastScan, healthOk, serverHealth, runtimeTarget, localStatus } =
    useWorkspaceStore();
  const [, setTick] = useState(0);

  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 30000);
    return () => clearInterval(t);
  }, []);

  const isLocalAgent = serverHealth?.runtime_mode === 'local_agent';
  let tone: 'live' | 'sample' | 'offline' | 'down' = 'sample';
  let label: string;
  let title: string;

  if (dataOrigin === 'fallback' && !isLocalAgent) {
    tone = 'offline';
    label = 'Offline demo data';
    title = 'No ARGUS API answered, so the dashboard is showing bundled sample data. Nothing here is live.';
  } else if (healthOk === false && (isLocalAgent || runtimeTarget === 'local')) {
    tone = 'down';
    label = 'Local engine unreachable';
    title = 'The local ARGUS engine did not answer the last health check.';
  } else if (isLocalAgent) {
    const recent = localStatus?.recent_scans?.[0];
    const effective = dataSource ?? (recent ? 'live_scan' : 'sample');
    if (effective === 'live_scan') {
      const scan = lastScan ?? (recent ? { ...recent, account_ids: undefined } : null);
      tone = 'live';
      const target = shortTarget(scan?.target, scan?.source_type, (scan as any)?.account_ids);
      const ago = timeAgo(scan?.scanned_at);
      label = `Live scan · ${target}${ago ? ` · ${ago}` : ''}`;
      title = scan
        ? `Data from scan ${scan.scan_id} (${scan.source_type}: ${scan.target})${scan.scanned_at ? ` at ${scan.scanned_at}` : ''}.`
        : 'Data from your latest local scan.';
    } else {
      tone = 'sample';
      label = 'Sample data · local engine';
      title = 'The local engine is running but has not scanned your infrastructure yet. Use Scan Repo / AWS.';
    }
  } else {
    tone = 'sample';
    label = 'Showcase · sample data';
    title = 'Public showcase: pre-seeded sample data only. Real scans run on the ARGUS local engine.';
  }

  const dot =
    tone === 'live' ? 'bg-forest' : tone === 'down' ? 'bg-garnet' : tone === 'offline' ? 'bg-saffron' : 'bg-lapis';

  return (
    <div
      className="hidden xl:flex items-center gap-1.5 px-2 py-1 bg-mist/60 border border-ink-border/60 rounded-control text-[11px] text-ink-muted font-mono max-w-[170px] 2xl:max-w-[280px] whitespace-nowrap min-w-0"
      title={title}
      data-testid="data-source-pill"
    >
      <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${dot}`} />
      <span className="truncate">{label}</span>
    </div>
  );
};
