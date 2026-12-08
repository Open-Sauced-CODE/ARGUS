import React from 'react';
import { AlertTriangle, Loader2, RefreshCw, ScanLine } from 'lucide-react';
import { useWorkspaceStore } from '../../store/workspaceStore';
import { isLocalBackend, timeAgo } from '../../api';

interface Props {
  loading: boolean;
  /** At least one load succeeded on this page. */
  loaded: boolean;
  error: string | null;
  onRetry?: () => void;
  /** What this page shows, for the empty-state sentence ("attack paths", "findings", ...). */
  subject?: string;
}

/**
 * Loading / no-scan-yet / error states for local-agent pages. Renders nothing on the public
 * showcase, which always has its (fictional) sample data.
 *
 * - First load in progress: a quiet loading line.
 * - The engine has no scan yet (data_source "none"): an empty state with a scan button.
 * - A refresh failed: the error, and if results from an earlier load are still on screen,
 *   the scan time they come from, so stale results are never mistaken for current ones.
 */
export const LocalDataNotice: React.FC<Props> = ({ loading, loaded, error, onRetry, subject = 'results' }) => {
  const { dataSource, lastScan, openOnboardingModal } = useWorkspaceStore();
  if (!isLocalBackend()) return null;

  if (error) {
    const retained = loaded && lastScan;
    return (
      <section
        role="alert"
        data-testid="local-data-error"
        className="p-3.5 bg-garnet/5 border border-garnet/30 rounded-2xl flex flex-col sm:flex-row sm:items-center justify-between gap-3"
      >
        <div className="flex items-start gap-3">
          <AlertTriangle className="w-4 h-4 text-garnet flex-shrink-0 mt-0.5" />
          <div className="space-y-0.5">
            <p className="text-xs font-semibold text-ink">Could not refresh from the local engine</p>
            <p className="text-[11px] text-ink-muted break-words">{error}</p>
            <p className="text-[11px] text-ink">
              {retained
                ? `Showing ${subject} from the scan taken ${new Date(lastScan!.scanned_at).toLocaleString()} (${timeAgo(
                    lastScan!.scanned_at
                  )}). They may be out of date.`
                : `No ${subject} to show until the engine answers.`}
            </p>
          </div>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="px-3 py-1.5 text-xs font-semibold bg-paper text-ink border border-ink-border rounded-control hover:bg-mist transition-colors flex items-center gap-1.5 flex-shrink-0"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Retry</span>
          </button>
        )}
      </section>
    );
  }

  if (!loaded && loading) {
    return (
      <p data-testid="local-data-loading" className="flex items-center gap-2 text-xs text-ink-muted">
        <Loader2 className="w-3.5 h-3.5 animate-spin" />
        <span>Loading {subject} from the local engine…</span>
      </p>
    );
  }

  if (loaded && dataSource === 'none') {
    return (
      <section
        data-testid="local-no-scan"
        className="p-4 bg-paper border border-ink-border rounded-2xl flex flex-col sm:flex-row sm:items-center justify-between gap-3"
      >
        <div className="flex items-start gap-3">
          <ScanLine className="w-5 h-5 text-peacock flex-shrink-0 mt-0.5" />
          <div className="space-y-0.5">
            <p className="text-sm font-semibold text-ink">No scan yet</p>
            <p className="text-xs text-ink-muted">
              Scan a Terraform folder, a Git repository, a Terraform plan file or a read-only AWS account. The scan runs
              on this device and its {subject} appear here.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={openOnboardingModal}
          className="px-3 py-1.5 text-xs font-semibold bg-ink text-paper rounded-control hover:bg-ink/90 transition-colors flex items-center gap-1.5 flex-shrink-0"
        >
          <ScanLine className="w-3.5 h-3.5" />
          <span>Run your first scan</span>
        </button>
      </section>
    );
  }

  return null;
};
