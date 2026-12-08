import React from 'react';
import { Lock } from 'lucide-react';
import { useWorkspaceStore } from '../../store/workspaceStore';

interface FooterTitleBlockProps {
  scanId: string;
  region: string;
  scannedTime: string;
  isOnDevice: boolean;
}

function formatScanTime(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

/**
 * Provenance footer. When the local engine has a real scan, its id, regions and time win over the
 * page's sample values, so the footer never shows demo metadata next to live data.
 */
export const FooterTitleBlock: React.FC<FooterTitleBlockProps> = ({
  scanId,
  region,
  scannedTime,
  isOnDevice,
}) => {
  const { lastScan, localStatus, serverHealth, dataSource } = useWorkspaceStore();
  const isLocalAgent = serverHealth?.runtime_mode === 'local_agent';
  const recent = localStatus?.recent_scans?.[0];
  const live = isLocalAgent && dataSource !== 'sample' ? lastScan ?? (recent ? { ...recent } : null) : null;

  const shownScanId = live?.scan_id || scanId;
  const shownRegion =
    (live && 'regions' in live && Array.isArray((live as any).regions) && (live as any).regions.length
      ? (live as any).regions.join(', ')
      : null) || region;
  const shownTime = live?.scanned_at ? formatScanTime(live.scanned_at) : scannedTime;
  const sourceLabel = live?.source_type ? `${live.source_type}` : isLocalAgent ? 'sample data' : 'showcase sample';

  return (
    <footer className="pt-3 pb-2 border-t border-ink-border/60 text-[13px] text-ink-muted">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-6 tabular-nums">
          <div className="flex items-center gap-2">
            <span className="text-ink-faint">Scan ID:</span>
            <span className="font-mono text-ink text-[12px] bg-paper px-2 py-0.5 rounded border border-ink-border/50">
              {shownScanId}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-ink-faint">Source:</span>
            <span className="font-medium text-ink capitalize">{sourceLabel}</span>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-ink-faint">Region:</span>
            <span className="font-medium text-ink">{shownRegion}</span>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-ink-faint">Scanned:</span>
            <span className="font-medium text-ink">{shownTime}</span>
          </div>
        </div>

        <div className="flex items-center gap-2 text-ink bg-paper border border-ink-border/60 px-3 py-1 rounded-control">
          <Lock strokeWidth={1.5} className="w-3.5 h-3.5 text-verdigris" />
          <span className="font-medium text-[12px]">
            {isOnDevice || isLocalAgent ? 'Processed on this device' : 'Remote verification'}
          </span>
        </div>
      </div>
    </footer>
  );
};
