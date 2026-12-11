import React, { useState, useMemo, useEffect } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import { useFindingsStore } from '../store/findingsStore';
import { useWorkspaceStore } from '../store/workspaceStore';
import {
  approveFinding as apiApproveFinding,
  exportFindingPatchApi,
  getAuditExportUrl,
  getFindings,
  getFindingsWithVerified,
  openPullRequestApi,
  getCliFixApi,
  rescanApi,
  copyText,
  downloadText,
  findingStateLabel,
  isLocalBackend,
} from '../api';
import { useLiveData } from '../hooks/useLiveData';
import { LocalDataNotice } from '../components/common/LocalDataNotice';
import { iamFindings, ExportPatchResult, OpenPrResult, CliFixResult } from '../types';
import { ScanProgress } from '../components/scan/ScanProgress';
import { useScanJob } from '../components/scan/useScanJob';
import { ConfidenceGauge } from '../components/approvals/ConfidenceGauge';
import { TrustDecisionPanel } from '../components/approvals/TrustDecisionPanel';
import { DiffViewer } from '../components/approvals/DiffViewer';
import { PatchIRViewer } from '../components/approvals/PatchIRViewer';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';
import {
  Check,
  ShieldCheck,
  ArrowRight,
  ExternalLink,
  Download,
  FileCode2,
  GitPullRequest,
  Terminal,
  Copy,
  RefreshCw,
  AlertTriangle,
  X,
  Workflow,
} from 'lucide-react';

const REMEDIATION_BADGES: Record<string, { label: string; className: string }> = {
  PATCH_EXPORTED: { label: 'Patch exported', className: 'bg-lapis/10 text-lapis border-lapis/30' },
  PR_OPENED: { label: 'PR opened', className: 'bg-peacock/10 text-peacock border-peacock/30' },
  BRANCH_CREATED: { label: 'Fix branch created', className: 'bg-peacock/10 text-peacock border-peacock/30' },
  VERIFIED: { label: 'Fixed: confirmed by re-scan', className: 'bg-verdigris/10 text-verdigris border-verdigris/30' },
};

const RemediationBadge: React.FC<{ status?: string | null }> = ({ status }) => {
  if (!status) return null;
  const badge = REMEDIATION_BADGES[status] || { label: status, className: 'bg-mist text-ink-muted border-ink-border' };
  return (
    <span className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[10.5px] font-medium whitespace-nowrap ${badge.className}`}>
      {badge.label}
    </span>
  );
};

/** Open/closed state in words, with the not-rechecked warning when a re-scan could not read the resource. */
const StateBadge: React.FC<{ finding: iamFindings }> = ({ finding }) => {
  const notRechecked = finding.coverage_state === 'not_rechecked';
  const closed = finding.remediation_status === 'VERIFIED' || finding.lifecycle?.state === 'closed';
  const cls = closed
    ? 'bg-verdigris/10 text-verdigris border-verdigris/30'
    : notRechecked
    ? 'bg-saffron/15 text-ink border-saffron/40'
    : 'bg-mist text-ink-muted border-ink-border';
  return (
    <span
      className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[10.5px] font-medium whitespace-nowrap ${cls}`}
      title={notRechecked ? finding.coverage_reason || undefined : undefined}
      data-testid="finding-state"
    >
      {findingStateLabel(finding)}
    </span>
  );
};

const STAGE_TEXT: Record<string, Record<string, string>> = {
  gate: {
    passed: 'Passed: the drafted fix passed the policy gate (checked against simulated attributes, not your live system).',
    failed: 'Failed: the drafted fix did not pass the policy gate.',
    not_run: 'Not run for this finding.',
  },
  patch: {
    validated: 'Exported and checked to apply cleanly to your Terraform.',
    exported_unvalidated: 'Exported, but it did not apply cleanly: review it before applying.',
    not_exported: 'Not exported yet.',
  },
  rescan: {
    confirmed: 'Confirmed: a re-scan that read this resource no longer reports the finding.',
    pending: 'Pending: apply the fix, then re-scan to confirm it.',
    not_rechecked: 'Not rechecked: the last re-scan could not read this resource, so the finding stays open.',
  },
};

/** The three meanings of "verified", kept apart. */
const VerificationStages: React.FC<{ finding: iamFindings }> = ({ finding }) => {
  const v = finding.lifecycle?.verification;
  if (!v) return null;
  const rows: Array<[string, string, string]> = [
    ['Policy gate', 'gate', v.gate],
    ['Patch', 'patch', v.patch],
    ['Re-scan', 'rescan', v.rescan],
  ];
  return (
    <div className="space-y-1.5" data-testid="verification-stages">
      <p className="text-[12px] uppercase font-mono text-ink-faint">Verification</p>
      <dl className="divide-y divide-ink-border/50 text-[12.5px]">
        {rows.map(([label, key, value]) => (
          <div key={key} className="py-1.5 flex gap-3">
            <dt className="w-24 flex-shrink-0 text-ink font-medium">{label}</dt>
            <dd className="text-ink-muted">{STAGE_TEXT[key][value] || value}</dd>
          </div>
        ))}
      </dl>
      {finding.coverage_state === 'not_rechecked' && finding.coverage_reason && (
        <p className="text-[12px] text-ink">Why it was not rechecked: {finding.coverage_reason}.</p>
      )}
      {finding.remediation_status === 'VERIFIED' && finding.verification_evidence && (
        <p className="text-[12px] text-ink">
          Evidence: {finding.verification_evidence}
          {finding.verified_at ? ` (${new Date(finding.verified_at).toLocaleString()})` : ''}.
        </p>
      )}
    </div>
  );
};

/** IaC finding with a Terraform source (patch / PR possible). Unknown provenance is treated as possibly IaC. */
function isIacFinding(f: iamFindings): boolean {
  if (f.source === 'live') return false;
  if (f.source === 'iac') return true;
  // Only a finding that names its Terraform file can produce a patch or PR (undefined counts as none).
  return typeof f.source_file === 'string' && f.source_file.length > 0;
}

/** Live (ClickOps) finding, or one without a Terraform file: AWS CLI fix applies. */
function wantsCliFix(f: iamFindings): boolean {
  return f.source === 'live' || !f.source_file;
}

const NUMBER_WORDS: Record<number, string> = {
  0: 'Zero',
  1: 'One',
  2: 'Two',
  3: 'Three',
  4: 'Four',
  5: 'Five',
  6: 'Six',
  7: 'Seven',
  8: 'Eight',
  9: 'Nine',
  10: 'Ten',
};

export const ApprovalsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const { runtimeTarget, workspaceRevision, serverHealth, localStatus, tenant, lastScan } = useWorkspaceStore();
  const isLocalAgent = runtimeTarget === 'local' && serverHealth?.runtime_mode === 'local_agent';

  const findings = useFindingsStore((s) => s.findings);

  const tabParam = searchParams.get('tab');
  const initialTab: 'pending' | 'applied' | 'verified' =
    tabParam === 'verified' || tabParam === 'applied' || tabParam === 'pending' ? tabParam : 'pending';
  const [activeTab, setActiveTab] = useState<'pending' | 'applied' | 'verified'>(initialTab);
  const [confirmationMessage, setConfirmationMessage] = useState<string | null>(null);
  const [approvalError, setApprovalError] = useState<string | null>(null);
  const [approving, setApproving] = useState(false);

  // Remediation output (local engine)
  const [busyAction, setBusyAction] = useState<null | 'export' | 'pr' | 'cli'>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [exportResult, setExportResult] = useState<ExportPatchResult | null>(null);
  const [prResult, setPrResult] = useState<OpenPrResult | null>(null);
  const [cliFix, setCliFix] = useState<CliFixResult | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [prConfirmOpen, setPrConfirmOpen] = useState(false);
  const [prPush, setPrPush] = useState(true);

  // Verified findings (fixed and confirmed gone by a re-scan)
  const [verifiedFindings, setVerifiedFindings] = useState<iamFindings[]>([]);
  const [verifiedNote, setVerifiedNote] = useState<string | null>(null);
  const rescan = useScanJob();

  // Filter queues
  const pendingQueue = useMemo(() => {
    return findings.filter(
      (f) => f.auto_apply_status === 'NEEDS_APPROVAL' || f.auto_apply_status === 'ESCALATED'
    );
  }, [findings]);

  const appliedQueue = useMemo(() => {
    return findings.filter(
      (f) => f.auto_apply_status === 'APPROVED' || f.auto_apply_status === 'APPLIED'
    );
  }, [findings]);

  const currentList =
    activeTab === 'pending' ? pendingQueue : activeTab === 'applied' ? appliedQueue : verifiedFindings;
  const allKnown = useMemo(() => [...findings, ...verifiedFindings], [findings, verifiedFindings]);

  // Sync selected finding with URL query param ?finding=<id>
  const urlFindingId = searchParams.get('finding');
  const selectedFindingId = useMemo(() => {
    if (urlFindingId && currentList.some((f) => f.finding_id === urlFindingId)) {
      return urlFindingId;
    }
    // Also check if urlFindingId is in the other list and switch tab
    if (urlFindingId) {
      const inOther = allKnown.find((f) => f.finding_id === urlFindingId);
      if (inOther) {
        return urlFindingId;
      }
    }
    return currentList[0]?.finding_id || findings[0]?.finding_id || '';
  }, [urlFindingId, currentList, findings, allKnown]);

  // If URL finding exists in a different tab, adjust active tab
  useEffect(() => {
    if (urlFindingId) {
      const isPending = pendingQueue.some((f) => f.finding_id === urlFindingId);
      const isApplied = appliedQueue.some((f) => f.finding_id === urlFindingId);
      const isVerified = verifiedFindings.some((f) => f.finding_id === urlFindingId);
      if (isPending && activeTab !== 'pending') {
        setActiveTab('pending');
      } else if (isApplied && !isPending && activeTab !== 'applied') {
        setActiveTab('applied');
      } else if (isVerified && !isPending && !isApplied && activeTab !== 'verified') {
        setActiveTab('verified');
      }
    }
  }, [urlFindingId, pendingQueue, appliedQueue, verifiedFindings, activeTab]);

  const selectedFinding: iamFindings | undefined = useMemo(() => {
    return allKnown.find((f) => f.finding_id === selectedFindingId);
  }, [allKnown, selectedFindingId]);

  const clearActionPanels = () => {
    setActionError(null);
    setExportResult(null);
    setPrResult(null);
    setCliFix(null);
    setPrConfirmOpen(false);
  };

  const handleSelectFinding = (findingId: string) => {
    setConfirmationMessage(null);
    setApprovalError(null);
    clearActionPanels();
    setSearchParams({ finding: findingId }, { replace: true });
  };

  // Refresh findings on mount or when runtime target / workspace updates. Against the local engine a
  // failure is shown (the queue keeps what it last loaded); there is no fallback to sample findings.
  const findingsLoad = useLiveData<number>(
    async () => (await getFindings()).length,
    [runtimeTarget, workspaceRevision],
    () => 0
  );
  useEffect(() => {
    if (!isLocalAgent) {
      setVerifiedFindings([]);
      return;
    }
    let cancelled = false;
    getFindingsWithVerified()
      .then((res) => {
        if (!cancelled) {
          setVerifiedFindings(res.verified);
          setVerifiedNote(null);
        }
      })
      .catch((err: any) => {
        if (!cancelled) {
          setVerifiedFindings([]);
          setVerifiedNote(err?.message || 'Verified findings are unavailable on this engine.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [runtimeTarget, workspaceRevision, isLocalAgent]);

  const flashCopied = (key: string) => {
    setCopied(key);
    setTimeout(() => setCopied((k) => (k === key ? null : k)), 2000);
  };

  const handleExportPatch = async (f: iamFindings) => {
    setBusyAction('export');
    setActionError(null);
    setPrResult(null);
    setCliFix(null);
    try {
      const res = await exportFindingPatchApi(f.finding_id);
      setExportResult(res);
    } catch (err: any) {
      setExportResult(null);
      setActionError(err?.message || 'Patch export failed.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleOpenPr = async (f: iamFindings) => {
    setPrConfirmOpen(false);
    setBusyAction('pr');
    setActionError(null);
    setCliFix(null);
    try {
      const res = await openPullRequestApi(f.finding_id, prPush);
      setPrResult(res);
    } catch (err: any) {
      setPrResult(null);
      setActionError(err?.message || 'Could not open a pull request.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleCliFix = async (f: iamFindings) => {
    setBusyAction('cli');
    setActionError(null);
    setExportResult(null);
    setPrResult(null);
    try {
      const res = await getCliFixApi(f.finding_id);
      setCliFix(res);
      if (res.supported && res.commands.length > 0) {
        const ok = await copyText(res.commands.join('\n'));
        if (ok) flashCopied('cli');
      }
    } catch (err: any) {
      setCliFix(null);
      setActionError(err?.message || 'AWS CLI fix unavailable.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleRescan = async () => {
    setConfirmationMessage(null);
    clearActionPanels();
    await rescan.run(() => rescanApi());
  };

  const handleApprove = async (id: string) => {
    setApprovalError(null);
    setConfirmationMessage(null);
    setApproving(true);
    const nextIdx = pendingQueue.findIndex((f) => f.finding_id === id);
    try {
      const res = await apiApproveFinding(id, allKnown.find((f) => f.finding_id === id)?.review_digest);
      setConfirmationMessage(
        res.offline
          ? 'Approved, awaiting verification (recorded in this browser only: no ARGUS engine is reachable). Nothing is deployed.'
          : isLocalBackend()
          ? 'Approved, awaiting verification. ARGUS does not deploy changes: export the patch or open a PR, apply it through your own pipeline, then re-scan. The finding stays open, and the compliance score is unchanged, until a re-scan confirms the fix.'
          : 'Approved, awaiting verification (sample workspace). The finding stays open until a re-scan confirms the fix.'
      );

      // Select the next pending item
      const remainingPending = pendingQueue.filter((f) => f.finding_id !== id);
      if (remainingPending.length > 0) {
        const nextItem = remainingPending[nextIdx] || remainingPending[0];
        setSearchParams({ finding: nextItem.finding_id }, { replace: true });
      }
    } catch (err: any) {
      setApprovalError(err?.message || 'Could not approve finding.');
    } finally {
      setApproving(false);
    }
  };

  // Headline from data: spell 1 to 10
  const pendingCount = pendingQueue.length;
  const countWord = NUMBER_WORDS[pendingCount] || String(pendingCount);
  const headline =
    pendingCount === 1
      ? 'One fix needs your approval.'
      : `${countWord} fixes need your approval.`;

  // Tier line formatting
  const getTierLine = (f: iamFindings) => {
    if (f.tier_used === 'T0') {
      return `Tier 0: ${f.generator_model || 'deterministic template'}, ${f.latency_ms || 0.4} ms`;
    }
    if (f.tier_used === 'T1') {
      return `Tier 1: ${f.generator_model || 'argus-m1-sft'}, local model`;
    }
    return 'Tier 3: human review';
  };

  const isCertified =
    runtimeTarget === 'local'
      ? Boolean(localStatus?.m2_status?.certified)
      : Boolean(serverHealth?.m2_certified);

  return (
    <div className="w-full space-y-6">
      {/* 1. Header Section */}
      <section className="space-y-1.5 max-w-2xl">
        <h1 className="font-headline text-3xl sm:text-4xl text-ink tracking-tight font-medium">
          {headline}
        </h1>
        <p className="text-[15px] text-ink-muted">
          {!isCertified
            ? 'Automatic apply is off: every fix needs a human decision. Approved fixes stay open until a re-scan confirms them.'
            : 'Approved fixes stay open until a re-scan confirms them.'}
        </p>
      </section>

      <LocalDataNotice
        loading={findingsLoad.loading}
        loaded={findingsLoad.loaded}
        error={findingsLoad.error}
        onRetry={findingsLoad.reload}
        subject="findings"
      />

      {/* 2. Main Two-Pane Section with Hairline Divider (no boxed cards) */}
      <section
        aria-label="Approvals Workspace"
        className="grid grid-cols-1 lg:grid-cols-12 lg:divide-x lg:divide-ink-border border-y border-ink-border py-4 min-h-[520px]"
      >
        {/* Left Pane: Queue Tabs & List (col-span-5) */}
        <div className="lg:col-span-5 pr-0 lg:pr-6 flex flex-col justify-between">
          <div>
            {/* Underlined Text Tabs (not chips) */}
            <div className="flex items-center gap-6 border-b border-ink-border/60 pb-2">
              <button
                type="button"
                onClick={() => {
                  setActiveTab('pending');
                  setConfirmationMessage(null);
                  if (pendingQueue.length > 0) {
                    setSearchParams({ finding: pendingQueue[0].finding_id }, { replace: true });
                  }
                }}
                className={`text-[14px] font-medium transition-colors pb-1 border-b-2 -mb-[9px] ${
                  activeTab === 'pending'
                    ? 'border-peacock text-peacock font-semibold'
                    : 'border-transparent text-ink-muted hover:text-ink'
                }`}
              >
                Needs approval ({pendingQueue.length})
              </button>

              <button
                type="button"
                onClick={() => {
                  setActiveTab('applied');
                  setConfirmationMessage(null);
                  if (appliedQueue.length > 0) {
                    setSearchParams({ finding: appliedQueue[0].finding_id }, { replace: true });
                  }
                }}
                className={`text-[14px] font-medium transition-colors pb-1 border-b-2 -mb-[9px] ${
                  activeTab === 'applied'
                    ? 'border-peacock text-peacock font-semibold'
                    : 'border-transparent text-ink-muted hover:text-ink'
                }`}
              >
                Awaiting verification ({appliedQueue.length})
              </button>

              {isLocalAgent && (
                <button
                  type="button"
                  onClick={() => {
                    setActiveTab('verified');
                    setConfirmationMessage(null);
                    if (verifiedFindings.length > 0) {
                      setSearchParams({ finding: verifiedFindings[0].finding_id }, { replace: true });
                    }
                  }}
                  className={`text-[14px] font-medium transition-colors pb-1 border-b-2 -mb-[9px] ${
                    activeTab === 'verified'
                      ? 'border-peacock text-peacock font-semibold'
                      : 'border-transparent text-ink-muted hover:text-ink'
                  }`}
                >
                  Fixed ({verifiedFindings.length})
                </button>
              )}
            </div>

            {/* Finding Ruled Rows */}
            {currentList.length === 0 ? (
              <div className="py-12 text-center text-ink-muted text-[13.5px]">
                {activeTab === 'pending'
                  ? 'All pending fixes have been reviewed.'
                  : activeTab === 'applied'
                  ? 'No approved fixes waiting for a re-scan.'
                  : verifiedNote || 'Nothing confirmed fixed yet. Apply an exported patch or merge the PR, then re-scan.'}
              </div>
            ) : (
              <div className="divide-y divide-ink-border/50 pt-1">
                {currentList.map((item) => {
                  const isSelected = item.finding_id === selectedFindingId;
                  const isEscalated = item.auto_apply_status === 'ESCALATED' || item.escalated;
                  const numericConf =
                    typeof item.m2_confidence === 'number'
                      ? item.m2_confidence
                      : typeof item.confidence === 'number'
                      ? item.confidence
                      : null;
                  const confPct = isEscalated
                    ? 'Escalated'
                    : numericConf !== null
                    ? `${Math.round(numericConf * 100)}%`
                    : 'Review';

                  return (
                    <div
                      key={item.finding_id}
                      onClick={() => handleSelectFinding(item.finding_id)}
                      className={`py-3 px-2 flex items-center justify-between gap-3 group cursor-pointer rounded-control transition-colors ${
                        isSelected
                          ? 'bg-ink-border/40 font-medium'
                          : 'hover:bg-ink-border/20'
                      }`}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          handleSelectFinding(item.finding_id);
                        }
                      }}
                    >
                      {/* Left: Title & Resource */}
                      <div className="flex-1 min-w-0 pr-2">
                        <p className={`text-[13.5px] truncate transition-colors ${
                          isSelected ? 'text-peacock font-semibold' : 'text-ink group-hover:text-peacock'
                        }`}>
                          {item.title}
                        </p>
                        <p className="font-mono text-[11px] text-ink-muted truncate mt-0.5">
                          {item.resource_id}
                        </p>
                        <div className="mt-1 flex flex-wrap gap-1">
                          <StateBadge finding={item} />
                        </div>
                      </div>

                      {/* Right: Confidence tabular */}
                      <div className="text-right flex-shrink-0">
                        <span
                          title={
                            isEscalated
                              ? 'Escalated: no gate-passing automatic fix; a security architect decides'
                              : numericConf === null
                              ? 'Needs human review (no certified M2 confidence)'
                              : `M2 confidence ${confPct}`
                          }
                          className={`text-[13px] font-sans tabular-nums ${
                          isEscalated
                            ? 'text-garnet font-medium text-[11.5px]'
                            : numericConf === null
                            ? 'text-ink-muted text-[11.5px]'
                            : numericConf >= 0.95
                            ? 'text-verdigris font-semibold'
                            : 'text-saffron font-semibold'
                        }`}>
                          {confPct}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Quiet threshold line below the list */}
          <div className="pt-4 border-t border-ink-border/50 text-[12px] text-ink-muted space-y-3">
            <div>Auto-apply threshold: 95%{isCertified ? '' : ' (provisional)'}</div>
            {isLocalAgent && (
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>Applied a patch or merged a PR? Re-scan to confirm the finding is gone.</span>
                  <button
                    type="button"
                    disabled={rescan.running}
                    onClick={handleRescan}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-peacock disabled:opacity-50"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${rescan.running ? 'animate-spin' : ''}`} />
                    <span>{rescan.running ? 'Re-scanning...' : 'Re-scan to verify'}</span>
                  </button>
                </div>
                {rescan.status && <ScanProgress status={rescan.status} compact title="Re-scan" />}
              </div>
            )}
          </div>
        </div>

        {/* Right Pane: Selected Finding Inspection (col-span-7) */}
        <div className="lg:col-span-7 pl-0 lg:pl-6 pt-6 lg:pt-0 flex flex-col justify-between">
          {selectedFinding ? (
            <div className="space-y-5">
              {/* a) Title, Rule, Severity, Resource ID */}
              <div className="space-y-1.5 pb-2 border-b border-ink-border/60">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <span className="font-mono text-[12px] text-ink-muted flex items-center gap-2">
                    <span>{selectedFinding.finding_id}</span>
                    <RemediationBadge status={selectedFinding.remediation_status} />
                    <StateBadge finding={selectedFinding} />
                  </span>
                  <span className="text-[12px] font-medium text-ink bg-mist px-2 py-0.5 rounded">
                    Severity: {selectedFinding.severity.charAt(0).toUpperCase() + selectedFinding.severity.slice(1).toLowerCase()}
                  </span>
                </div>

                <h2 className="font-headline text-2xl text-ink font-medium">
                  {selectedFinding.title}
                </h2>

                <div className="flex items-center gap-2 text-[12.5px] text-ink-muted font-sans flex-wrap">
                  <span>Rule: {selectedFinding.rule_title || selectedFinding.rule_id}</span>
                  <span className="text-ink-border">•</span>
                  <span className="font-mono text-peacock">{selectedFinding.resource_id}</span>
                </div>
              </div>

              {/* b) Tier Line in Plain Text */}
              <div className="text-[13px] text-ink-muted font-sans">
                {getTierLine(selectedFinding)}
              </div>

              {/* c) Confidence Semicircle Gauge */}
              <div className="border-y border-ink-border/50 py-3">
                <ConfidenceGauge
                  confidence={selectedFinding.m2_confidence ?? (selectedFinding.confidence === 'n/a' ? null : (selectedFinding.confidence as number))}
                  threshold={selectedFinding.conformal_threshold || 0.95}
                  escalated={selectedFinding.auto_apply_status === 'ESCALATED' || selectedFinding.escalated}
                />
              </div>

              {/* c2) Phase 7 trust decision: banner, p-hat, threshold used, gate checks, top contributors */}
              <div className="border-b border-ink-border/50 pb-3">
                <TrustDecisionPanel finding={selectedFinding} />
              </div>

              {/* d) Side-by-Side Code Diff */}
              <div>
                <DiffViewer
                  diff={selectedFinding.diff}
                  isEscalated={selectedFinding.auto_apply_status === 'ESCALATED' || selectedFinding.escalated}
                />
              </div>

              {/* e) Patch-IR Collapsible JSON */}
              <div>
                <PatchIRViewer patchIr={selectedFinding.patch_ir} />
              </div>

              {/* e2) Gate / patch / re-scan: three different "verified" */}
              <VerificationStages finding={selectedFinding} />

              {/* Confirmation & Error Notifications */}
              {confirmationMessage && (
                <div className="p-3 bg-verdigris/10 border border-verdigris/30 rounded-control text-verdigris text-[13px] font-medium flex items-center gap-2">
                  <Check className="w-4 h-4 flex-shrink-0" />
                  <span>{confirmationMessage}</span>
                </div>
              )}
              {approvalError && (
                <div className="p-3 bg-garnet/10 border border-garnet/30 rounded-control text-garnet text-[13px] font-medium">
                  {approvalError}
                </div>
              )}

              {/* f) Actions */}
              <div className="flex flex-wrap items-center gap-4 pt-2">
                {selectedFinding.auto_apply_status === 'NEEDS_APPROVAL' && activeTab !== 'verified' && (
                  <button
                    type="button"
                    disabled={approving}
                    onClick={() => handleApprove(selectedFinding.finding_id)}
                    className="inline-flex items-center gap-2 px-5 py-2.5 rounded-control bg-peacock text-paper font-medium text-[13.5px] hover:bg-peacock-hover active:bg-peacock-dark transition-colors shadow-sm disabled:opacity-60"
                  >
                    <span>{approving ? 'Recording approval...' : 'Approve fix'}</span>
                    <ArrowRight className="w-4 h-4" />
                  </button>
                )}

                {(selectedFinding.auto_apply_status === 'APPROVED' || selectedFinding.auto_apply_status === 'APPLIED') &&
                  selectedFinding.remediation_status !== 'VERIFIED' && (
                    <div
                      className="inline-flex items-center gap-2 px-3.5 py-2 rounded-control bg-mist text-ink font-medium text-[13px] border border-ink-border"
                      title="ARGUS does not deploy changes. The finding stays open until a re-scan that reads this resource no longer reports it."
                    >
                      <Check className="w-4 h-4 text-peacock" />
                      <span>Approved, awaiting verification</span>
                    </div>
                  )}

                {selectedFinding.remediation_status === 'VERIFIED' && (
                  <div className="inline-flex items-center gap-2 px-3.5 py-2 rounded-control bg-verdigris/15 text-verdigris font-medium text-[13px]">
                    <ShieldCheck className="w-4 h-4" />
                    <span>Fixed: confirmed by re-scan</span>
                  </div>
                )}

                <Link
                  to={`/proof?finding=${selectedFinding.finding_id}`}
                  className="inline-flex items-center gap-1.5 text-[13px] font-medium text-peacock hover:underline px-2 py-1"
                >
                  <span>View privacy receipt</span>
                  <ExternalLink className="w-3.5 h-3.5" />
                </Link>
                <Link
                  to={`/workflows?finding=${encodeURIComponent(selectedFinding.finding_id)}`}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control bg-lapis text-white hover:bg-lapis/90 text-[12.5px] font-medium"
                >
                  <Workflow className="w-3.5 h-3.5" />
                  <span>Run agent workflow</span>
                  {selectedFinding.workflow_repair_profile === 'ollama' && <span className="text-[11px]">· Hybrid repair</span>}
                </Link>
              </div>

              {isLocalAgent && activeTab !== 'verified' && (
                <div className="flex flex-wrap items-center gap-2">
                  {isIacFinding(selectedFinding) && !(selectedFinding.auto_apply_status === 'ESCALATED' || selectedFinding.escalated) && (
                    <>
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => handleExportPatch(selectedFinding)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink disabled:opacity-50"
                      >
                        <FileCode2 className="w-3.5 h-3.5 text-peacock" />
                        <span>{busyAction === 'export' ? 'Exporting...' : 'Export .patch'}</span>
                      </button>
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => {
                          setActionError(null);
                          setPrConfirmOpen(true);
                        }}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink disabled:opacity-50"
                      >
                        <GitPullRequest className="w-3.5 h-3.5 text-peacock" />
                        <span>{busyAction === 'pr' ? 'Opening PR...' : 'Open PR'}</span>
                      </button>
                    </>
                  )}
                  {wantsCliFix(selectedFinding) && (
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => handleCliFix(selectedFinding)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink disabled:opacity-50"
                    >
                      <Terminal className="w-3.5 h-3.5 text-peacock" />
                      <span>{busyAction === 'cli' ? 'Loading...' : copied === 'cli' ? 'Copied AWS CLI fix' : 'Copy AWS CLI fix'}</span>
                    </button>
                  )}
                  <a
                    href={getAuditExportUrl()}
                    download
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-forest"
                  >
                    <Download className="w-3.5 h-3.5" />
                    <span>DPDP Audit ZIP</span>
                  </a>
                </div>
              )}

              {actionError && (
                <div className="p-3 bg-garnet/10 border border-garnet/30 rounded-control text-garnet text-[13px] font-medium flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                  <span>{actionError}</span>
                </div>
              )}

              {/* Exported patch */}
              {exportResult && (
                <div className="space-y-2 p-3 bg-paper border border-ink-border rounded-control" data-testid="patch-result">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[13px] font-medium text-ink">
                      <FileCode2 className="w-4 h-4 text-peacock" />
                      <span>Unified patch exported</span>
                      {exportResult.applies_cleanly ? (
                        <span className="px-1.5 py-0.5 rounded border text-[10.5px] font-medium bg-verdigris/10 text-verdigris border-verdigris/30">
                          Applies cleanly (git apply --check)
                        </span>
                      ) : (
                        <span className="px-1.5 py-0.5 rounded border text-[10.5px] font-medium bg-saffron/15 text-saffron-dark border-saffron/30">
                          Does not apply cleanly: review before applying
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-3">
                      <button
                        type="button"
                        onClick={async () => {
                          if (await copyText(exportResult.content)) flashCopied('patch');
                        }}
                        className="text-[12px] text-peacock hover:underline flex items-center gap-1"
                      >
                        <Copy className="w-3.5 h-3.5" />
                        <span>{copied === 'patch' ? 'Copied' : 'Copy'}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          downloadText(
                            (exportResult.patch_path || '').split(/[\\/]/).pop() || `${exportResult.finding_id || selectedFinding.finding_id}.patch`,
                            exportResult.content
                          )
                        }
                        className="text-[12px] text-peacock hover:underline flex items-center gap-1"
                      >
                        <Download className="w-3.5 h-3.5" />
                        <span>Download</span>
                      </button>
                    </div>
                  </div>
                  {exportResult.patch_path && (
                    <p className="text-[11.5px] text-ink-muted">
                      Saved to <code className="font-mono text-ink">{exportResult.patch_path}</code>. Apply with{' '}
                      <code className="font-mono">git apply</code> in your repository, then re-scan to verify.
                    </p>
                  )}
                  <pre className="p-3 bg-ink text-paper rounded-control text-[11px] font-mono overflow-auto max-h-72 whitespace-pre">
                    {exportResult.content || '(empty patch)'}
                  </pre>
                </div>
              )}

              {/* Pull request result */}
              {prResult && (
                <div className="space-y-1.5 p-3 bg-paper border border-ink-border rounded-control text-[12.5px]" data-testid="pr-result">
                  <div className="flex items-center gap-2 font-medium text-ink">
                    <GitPullRequest className="w-4 h-4 text-peacock" />
                    <span>{prResult.pr_url ? 'Pull request opened' : prResult.pushed ? 'Branch pushed' : 'Branch created locally'}</span>
                  </div>
                  <p className="text-ink-muted">
                    Branch <code className="font-mono text-ink">{prResult.branch}</code>
                    {prResult.commit ? (
                      <>
                        {' '}at <code className="font-mono text-ink">{prResult.commit.slice(0, 10)}</code>
                      </>
                    ) : null}
                    {prResult.pushed ? ', pushed to origin.' : ', not pushed.'} Your current branch was not changed.
                  </p>
                  {prResult.message && <p className="text-ink-muted">{prResult.message}</p>}
                  {prResult.pr_url ? (
                    <a href={prResult.pr_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-peacock font-medium hover:underline">
                      <span>{prResult.pr_url}</span>
                      <ExternalLink className="w-3.5 h-3.5" />
                    </a>
                  ) : prResult.compare_url ? (
                    <a href={prResult.compare_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-peacock font-medium hover:underline">
                      <span>Create the pull request on GitHub</span>
                      <ExternalLink className="w-3.5 h-3.5" />
                    </a>
                  ) : null}
                </div>
              )}

              {/* AWS CLI fix */}
              {cliFix && (
                <div className="space-y-2 p-3 bg-paper border border-ink-border rounded-control" data-testid="cli-fix">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-[13px] font-medium text-ink">
                      <Terminal className="w-4 h-4 text-peacock" />
                      <span>AWS CLI fix for a human to run</span>
                    </div>
                    {cliFix.commands.length > 0 && (
                      <button
                        type="button"
                        onClick={async () => {
                          if (await copyText(cliFix.commands.join('\n'))) flashCopied('cli');
                        }}
                        className="text-[12px] text-peacock hover:underline flex items-center gap-1"
                      >
                        <Copy className="w-3.5 h-3.5" />
                        <span>{copied === 'cli' ? 'Copied' : 'Copy all'}</span>
                      </button>
                    )}
                  </div>
                  {!cliFix.supported && (
                    <p className="text-[12px] text-saffron-dark">No automated CLI fix exists for this rule.</p>
                  )}
                  {cliFix.commands.length > 0 && (
                    <pre className="p-3 bg-ink text-paper rounded-control text-[11px] font-mono overflow-auto max-h-60 whitespace-pre-wrap break-all">
                      {cliFix.commands.join('\n')}
                    </pre>
                  )}
                  {cliFix.notes && <p className="text-[12px] text-ink-muted whitespace-pre-line">{cliFix.notes}</p>}
                  <p className="text-[11.5px] text-ink-faint">ARGUS never runs these commands. Review them, run them with your own credentials, then re-scan to verify.</p>
                </div>
              )}

              {/* Open PR confirmation */}
              {prConfirmOpen && (
                <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-ink/60 backdrop-blur-sm animate-fade-in">
                  <div className="relative w-full max-w-lg bg-paper border border-ink-border shadow-2xl rounded-2xl overflow-hidden" role="dialog" aria-modal="true" aria-label="Open pull request">
                    <div className="flex items-center justify-between px-6 py-4 border-b border-ink-border/60">
                      <div className="flex items-center gap-2">
                        <GitPullRequest className="w-5 h-5 text-peacock" />
                        <h2 className="font-headline text-lg font-bold text-ink">Open a pull request?</h2>
                      </div>
                      <button
                        type="button"
                        onClick={() => setPrConfirmOpen(false)}
                        className="p-1.5 text-ink-muted hover:text-ink hover:bg-mist rounded-control transition-colors"
                        aria-label="Cancel"
                      >
                        <X className="w-5 h-5" />
                      </button>
                    </div>
                    <div className="p-6 space-y-3 text-[13px] text-ink-muted">
                      <p>
                        In the git repository that contains{' '}
                        <code className="font-mono text-ink break-all">{selectedFinding.source_file || selectedFinding.resource_address || selectedFinding.resource_id}</code>,
                        ARGUS will:
                      </p>
                      <ul className="list-disc pl-5 space-y-1">
                        <li>create branch <code className="font-mono text-ink">argus/fix-{selectedFinding.finding_id}</code> from your current HEAD,</li>
                        <li>apply this patch and commit it,</li>
                        <li>{prPush ? 'push the branch to origin and open a PR when the GitHub CLI is signed in,' : 'keep the branch local (no push),'}</li>
                        <li>switch back to your original branch. Files with uncommitted changes are never touched.</li>
                      </ul>
                      <p>ARGUS never deploys: merging and applying the change stays with your team.</p>
                      <label className="flex items-center gap-2 text-ink">
                        <input type="checkbox" checked={prPush} onChange={(e) => setPrPush(e.target.checked)} />
                        <span>Push the branch to origin</span>
                      </label>
                    </div>
                    <div className="flex items-center justify-end gap-2 px-6 py-4 border-t border-ink-border/60">
                      <button
                        type="button"
                        onClick={() => setPrConfirmOpen(false)}
                        className="px-3 py-1.5 text-xs font-medium text-ink-muted hover:text-ink"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => handleOpenPr(selectedFinding)}
                        className="px-4 py-2 text-xs font-semibold bg-peacock text-paper rounded-control hover:bg-peacock-hover transition-colors flex items-center gap-1.5 shadow-sm"
                      >
                        <GitPullRequest className="w-3.5 h-3.5" />
                        <span>{prPush ? 'Create branch & push' : 'Create branch'}</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="py-20 text-center text-ink-muted text-[14px]">
              Select a finding from the queue to inspect details.
            </div>
          )}
        </div>
      </section>

      {/* 3. Footer Title Block */}
      <FooterTitleBlock
        scanId={isLocalBackend() ? lastScan?.scan_id || '' : tenant.tenantId || 'sample'}
        region={isLocalBackend() ? (lastScan?.regions || []).join(', ') : tenant.region || 'ap-south-1'}
        scannedTime={isLocalBackend() ? lastScan?.scanned_at || '' : tenant.connectedAt || ''}
        isOnDevice={true}
      />
    </div>
  );
};

export default ApprovalsPage;
