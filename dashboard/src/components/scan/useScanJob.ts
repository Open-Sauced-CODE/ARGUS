import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, ScanStartOutcome, pollScanJob, refreshWorkspaceAfterScan } from '../../api';
import { ScanJobStatus, ScanResultPayload } from '../../types';

function statusFromSyncResult(result: ScanResultPayload): ScanJobStatus {
  return {
    scan_id: result.scan_id,
    state: 'done',
    stage: 'done',
    progress: 1,
    counts: {
      nodes: result.nodes_count,
      edges: result.edges_count,
      findings: result.findings_count,
      resources: result.resources_count,
    },
    warnings: result.warnings || result.watchlist_warnings || [],
    error: null,
    source_type: result.source_type,
    target: result.target,
    result,
  };
}

function statusFromError(err: any, sourceType?: string): ScanJobStatus {
  const body = err instanceof ApiError ? err.body : undefined;
  return {
    scan_id: '',
    state: 'failed',
    stage: 'queued',
    progress: 0,
    counts: {},
    warnings: [],
    error: err?.message || 'Scan failed.',
    code: body?.code || null,
    forbidden_permissions: Array.isArray(body?.forbidden_permissions) ? body.forbidden_permissions : [],
    source_type: sourceType,
  };
}

/**
 * Start a local-engine scan job and follow its real status (polled ~700 ms) until it finishes,
 * then refresh every store so all pages show the new scan.
 */
export function useScanJob() {
  const [status, setStatus] = useState<ScanJobStatus | null>(null);
  const [running, setRunning] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, []);

  const safeSet = (st: ScanJobStatus | null) => {
    if (mountedRef.current) setStatus(st);
  };

  const follow = useCallback(async (scanId: string, sourceType?: string): Promise<ScanJobStatus> => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setRunning(true);
    safeSet({
      scan_id: scanId,
      state: 'running',
      stage: 'queued',
      progress: 0,
      counts: {},
      warnings: [],
      error: null,
      source_type: sourceType,
    });
    try {
      const final = await pollScanJob(
        scanId,
        (st) => safeSet({ ...st, source_type: st.source_type || sourceType }),
        { signal: controller.signal }
      );
      if (final.state === 'done') {
        await refreshWorkspaceAfterScan();
      }
      return final;
    } finally {
      if (mountedRef.current) setRunning(false);
    }
  }, []);

  const run = useCallback(
    async (start: () => Promise<ScanStartOutcome>, sourceType?: string): Promise<ScanJobStatus | null> => {
      setRunning(true);
      safeSet({
        scan_id: '',
        state: 'running',
        stage: 'queued',
        progress: 0,
        counts: {},
        warnings: [],
        error: null,
        source_type: sourceType,
      });
      try {
        const outcome = await start();
        if (outcome.kind === 'done') {
          const st = statusFromSyncResult(outcome.result);
          safeSet(st);
          await refreshWorkspaceAfterScan();
          if (mountedRef.current) setRunning(false);
          return st;
        }
        return await follow(outcome.scan_id, sourceType);
      } catch (err: any) {
        if (err?.name === 'AbortError') return null;
        const st = statusFromError(err, sourceType);
        safeSet(st);
        if (mountedRef.current) setRunning(false);
        return st;
      }
    },
    [follow]
  );

  const reset = useCallback(() => {
    if (!running) setStatus(null);
  }, [running]);

  return { status, running, run, follow, reset };
}
