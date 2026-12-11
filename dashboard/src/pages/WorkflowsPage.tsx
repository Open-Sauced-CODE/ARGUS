import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  Clock,
  Cpu,
  ExternalLink,
  FileCode2,
  GitBranch,
  GitPullRequest,
  Loader2,
  Lock,
  Network,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Workflow as WorkflowIcon,
} from 'lucide-react';
import {
  approveWorkflowReviewApi,
  cancelWorkflowRunApi,
  checkWorkflowGitHubBaseApi,
  getFindings,
  getWorkflowEvidenceApi,
  getWorkflowRunApi,
  isLocalBackend,
  listWorkflowRunsApi,
  publishWorkflowDraftApi,
  scanGithubRepoApi,
  startWorkflowRunApi,
  submitWorkflowOwnerDecisionApi,
  syncWorkflowPrApi,
  timeAgo,
  verifyWorkflowDeploymentApi,
  verifyWorkflowSourceApi,
} from '../api';
import { iamFindings, WorkflowRun, WorkflowTraceStep } from '../types';
import { useWorkspaceStore } from '../store/workspaceStore';
import { useFindingsStore } from '../store/findingsStore';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  queued: { label: 'Queued', cls: 'bg-mist text-ink-muted border-ink-border' },
  investigating: { label: 'Investigating', cls: 'bg-lapis/10 text-lapis border-lapis/30' },
  awaiting_owner: { label: 'Awaiting owner', cls: 'bg-saffron/15 text-ink border-saffron/40' },
  drafting: { label: 'Drafting', cls: 'bg-lapis/10 text-lapis border-lapis/30' },
  ready_for_review: { label: 'Ready for review', cls: 'bg-peacock/10 text-peacock border-peacock/30' },
  approved: { label: 'Approved for dispatch', cls: 'bg-peacock/15 text-peacock border-peacock/40' },
  branch_pushed: { label: 'Branch pushed', cls: 'bg-saffron/15 text-ink border-saffron/40' },
  draft_pr_opened: { label: 'Draft PR opened', cls: 'bg-peacock/15 text-peacock border-peacock/40' },
  source_verified: { label: 'Source verified', cls: 'bg-verdigris/15 text-verdigris border-verdigris/40' },
  deployment_verified: { label: 'Deployment verified', cls: 'bg-forest/15 text-forest border-forest/40' },
  escalated: { label: 'Escalated / Abstained', cls: 'bg-saffron/15 text-ink border-saffron/40' },
  blocked: { label: 'Blocked / Unresolved', cls: 'bg-garnet/10 text-garnet border-garnet/30' },
  stale: { label: 'Stale (needs refresh)', cls: 'bg-garnet/10 text-garnet border-garnet/30' },
  cancelled: { label: 'Cancelled', cls: 'bg-mist text-ink-muted border-ink-border' },
  failed: { label: 'Failed', cls: 'bg-garnet/10 text-garnet border-garnet/30' },
};

const OBLIGATION_TONE: Record<string, string> = {
  pass: 'bg-verdigris/10 text-verdigris border-verdigris/30',
  fail: 'bg-garnet/10 text-garnet border-garnet/30',
  unresolved: 'bg-saffron/15 text-ink border-saffron/40',
  pending: 'bg-mist text-ink-muted border-ink-border',
};

function StatusPill({ status }: { status: string }) {
  const meta = STATUS_BADGE[status] || { label: status, cls: 'bg-mist text-ink-muted border-ink-border' };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded border text-[11px] font-medium whitespace-nowrap ${meta.cls}`}>
      {meta.label}
    </span>
  );
}

function AgentRunActivity({ run, running }: { run: WorkflowRun; running: boolean }) {
  const phases: Array<{ agent: string; steps: WorkflowTraceStep[] }> = [];
  const trace = run.agent_trace ?? [];
  for (const step of trace) {
    const agent = step.step_id.startsWith('repair_model_') ? 'Repair Drafter' : step.agent;
    const previous = phases[phases.length - 1];
    if (previous?.agent === agent) previous.steps.push(step);
    else phases.push({ agent, steps: [step] });
  }
  const active = [...trace].reverse().find(step => step.status === 'in_progress');
  const investigationModel = run.investigation?.model_review?.model;
  const repairModel = run.candidate?.tier_used === 'T1' ? run.candidate.generator_model : null;
  if (!phases.length) return null;

  return (
    <section aria-labelledby="agent-run-activity" className="border border-ink-border bg-paper rounded-panel overflow-hidden">
      <div className="flex flex-wrap justify-between gap-3 border-b border-ink-border px-4 py-3">
        <h3 id="agent-run-activity" className="flex items-center gap-2 text-sm font-semibold text-ink">
          <Sparkles className="h-4 w-4 text-peacock" aria-hidden="true" />
          Agent orchestration &amp; thinking trace
        </h3>
        <p role="status" className="text-xs text-ink-muted">
          {running ? (active ? `${active.agent} is working` : 'Waiting for the next step')
            : run.status === 'awaiting_owner' ? 'Waiting for owner decision'
            : run.status === 'ready_for_review' ? 'Waiting for diff review'
            : `${trace.length} recorded steps`}
        </p>
        {run.status === 'ready_for_review' && (
          <a href="#workflow-candidate" className="text-xs font-semibold text-peacock hover:underline">Review the frozen diff</a>
        )}
        {(investigationModel || repairModel || run.candidate?.fallback_reason) && (
          <div className="flex w-full flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-muted">
            {investigationModel && <span>Investigation model <code className="text-ink">{investigationModel}</code></span>}
            {repairModel && <span>Repair model <code className="text-ink">{repairModel}</code></span>}
            {run.candidate?.fallback_reason && <span>{run.candidate.fallback_reason}</span>}
          </div>
        )}
      </div>
      <ol className="divide-y divide-ink-border/60">
        {phases.map(({ agent, steps }) => (
          <li key={steps[0].step_id}>
            <details open className="group px-4 py-3">
              <summary className="flex list-none cursor-pointer items-center gap-2 text-[13px] font-semibold text-ink [&::-webkit-details-marker]:hidden">
                <ChevronRight className="h-3.5 w-3.5 text-ink-muted group-open:rotate-90" aria-hidden="true" />
                {agent}
              </summary>
              <ol className="mt-2 space-y-2 border-l border-ink-border pl-3 ml-1.5">
                {steps.map(step => {
                  const pending = step.status === 'in_progress' && running;
                  const complete = step.status === 'completed';
                  const bad = ['blocked', 'failed', 'unresolved'].includes(step.status);
                  const Icon = pending ? Loader2 : complete ? CheckCircle2 : bad ? AlertTriangle : Clock;
                  return (
                    <li key={step.step_id} className={`rounded-control border px-3 py-2 ${pending ? 'border-peacock/40 bg-peacock/5' : 'border-ink-border/60 bg-mist/30'}`}>
                      <div className="flex items-start gap-2 text-[12px]">
                        <Icon aria-hidden="true" className={`h-3.5 w-3.5 flex-none mt-0.5 ${pending ? 'text-peacock motion-safe:animate-spin' : complete ? 'text-verdigris' : bad ? 'text-garnet' : 'text-ink-muted'}`} />
                        <span className="sr-only">{pending ? 'Running' : complete ? 'Completed' : bad ? step.status : 'Pending'}</span>
                        <span className="font-medium text-ink">{step.thought || step.title}</span>
                      </div>
                      {step.observation && <p className="mt-1 pl-5 break-words text-[11.5px] text-ink-muted">{step.observation}</p>}
                    </li>
                  );
                })}
              </ol>
            </details>
          </li>
        ))}
      </ol>
    </section>
  );
}

export const WorkflowsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const { runtimeTarget, serverHealth, workspaceRevision, lastScan, tenant } = useWorkspaceStore();
  const isLocalAgent = isLocalBackend() || (runtimeTarget === 'local' && serverHealth?.runtime_mode === 'local_agent');
  const findings = useFindingsStore((s) => s.findings);

  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [workspaceId, setWorkspaceId] = useState<string>('');
  const [isSimulatedList, setIsSimulatedList] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selectedRunId = searchParams.get('run') || '';
  const initialFindingParam = searchParams.get('finding') || '';
  const [runSnapshot, setSelectedRun] = useState<WorkflowRun | null>(null);
  const selectedRun = runSnapshot?.run_id === selectedRunId ? runSnapshot : null;
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [githubBase, setGitHubBase] = useState<{
    runId: string;
    result: Awaited<ReturnType<typeof checkWorkflowGitHubBaseApi>>;
  } | null>(null);

  // Start run controls
  const [startFindingId, setStartFindingId] = useState<string>(initialFindingParam);
  const [profileChoice, setProfileChoice] = useState<'rules_only' | 'ollama' | null>(null);
  const lastSyncedOwner = useRef('');
  const lastSyncedReview = useRef('');
  const [ollamaPolicyEnabled, setOllamaPolicyEnabled] = useState(true);
  const [ollamaReady, setOllamaReady] = useState(false);
  const [reasoningModel, setReasoningModel] = useState<string | null>(null);

  // Owner decision form state (populated dynamically from repo ownership manifest / tags)
  const [ownerActor, setOwnerActor] = useState('');
  const [ownerRole] = useState('data_owner');
  const [ownerDecision, setOwnerDecision] = useState<'confirmed' | 'rejected' | 'disputed' | 'unknown'>('confirmed');
  const [intendedAccess, setIntendedAccess] = useState('private');
  const [ownerPrincipal, setOwnerPrincipal] = useState('');
  const [ownerRationale, setOwnerRationale] = useState('');
  const [approvedInput, setApprovedInput] = useState('');

  // Human reviewer form state
  const [reviewerName, setReviewerName] = useState('security-reviewer');
  const [reviewerRole, setReviewerRole] = useState('security_reviewer');
  const [allowlistedRepo, setAllowlistedRepo] = useState('');

  // Scoped evidence inspector
  const [inspectedEvidence, setInspectedEvidence] = useState<any | null>(null);

  const loadRuns = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [wfRes] = await Promise.all([
        listWorkflowRunsApi(),
        isLocalAgent ? getFindings().catch(() => []) : Promise.resolve([]),
      ]);
      const list = Array.isArray(wfRes.runs) ? wfRes.runs : [];
      setRuns(list);
      setWorkspaceId(wfRes.workspace_id || '');
      setIsSimulatedList(Boolean(wfRes.is_simulated));
      setOllamaPolicyEnabled(wfRes.ollama_policy_enabled !== false);
      setOllamaReady(Boolean(wfRes.workflow_hybrid_ready));
      setReasoningModel(wfRes.workflow_reasoning_model ?? null);
      if (list.length > 0) {
        setSearchParams((prev) => {
          if (prev.has('run')) return prev;
          const next = new URLSearchParams(prev);
          next.set('run', list[0].run_id);
          return next;
        }, { replace: true });
      }
    } catch (err: any) {
      setError(err?.message || 'Could not load remediation workflow runs.');
    } finally {
      setLoading(false);
    }
  }, [isLocalAgent, setSearchParams]);

  useEffect(() => {
    loadRuns();
  }, [workspaceRevision, runtimeTarget]);

  useEffect(() => {
    if (!selectedRun || selectedRun.run_id !== selectedRunId) return;
    const detail = selectedRun;
    const mapping = detail.source_ownership?.source_mapping;
    if (detail.join_summary?.owner_question && lastSyncedOwner.current !== detail.run_id) {
      lastSyncedOwner.current = detail.run_id;
      const question = detail.join_summary.owner_question;
      setOwnerPrincipal(detail.owner_decision?.principal ?? String(question.principal || ''));
      setIntendedAccess(detail.owner_decision?.intended_access ?? String(question.intended_access_proposed || 'private'));
      setOwnerActor(detail.owner_decision?.actor || detail.source_ownership?.data_approver ||
        detail.source_ownership?.accountable_owner || '');
      const recorded = detail.owner_decision?.decision;
      setOwnerDecision(recorded === 'rejected' || recorded === 'disputed' || recorded === 'unknown' ? recorded : 'confirmed');
      setOwnerRationale(detail.owner_decision?.rationale ?? '');
      setApprovedInput(detail.owner_decision?.repair_input ?? '');
    }
    if (mapping && lastSyncedReview.current !== detail.run_id) {
      lastSyncedReview.current = detail.run_id;
      setReviewerName(detail.review_approval?.reviewer ||
        detail.source_ownership?.code_reviewers?.[0]?.replace(/^@/, '') || 'security-reviewer');
      setAllowlistedRepo(mapping.repo_owner && mapping.repo_name ? mapping.repo_owner + '/' + mapping.repo_name : '');
    }
  }, [selectedRun, selectedRunId]);

  useEffect(() => {
    if (!selectedRunId) {
      setSelectedRun(null);
      return;
    }
    let active = true;
    setInspectedEvidence(null);
    setDetailLoading(true);
    setActionErr(null);
    getWorkflowRunApi(selectedRunId).then(detail => {
      if (active) setSelectedRun(detail);
    }).catch(err => {
      if (active) {
        setSelectedRun(null);
        setActionErr(err?.message || 'Could not load workflow run.');
      }
    }).finally(() => { if (active) setDetailLoading(false); });
    return () => { active = false; };
  }, [selectedRunId, runtimeTarget, workspaceRevision]);

  const pollingRun = selectedRun?.run_id === selectedRunId ? selectedRun : null;
  const publishing = actionBusy === 'publish_draft_pr' || actionBusy === 'publish_local_branch';
  const isRunThinking = Boolean(pollingRun && !pollingRun.is_simulated &&
    (publishing || ['queued', 'investigating', 'drafting'].includes(pollingRun.status)));

  useEffect(() => {
    if (!isRunThinking || !selectedRunId) return;
    let cancelled = false;
    let timer: number;
    async function poll() {
      try {
        const fresh = await getWorkflowRunApi(selectedRunId);
        if (cancelled) return;
        setSelectedRun(current => current?.run_id === fresh.run_id && current.revision > fresh.revision ? current : fresh);
        if (!publishing && !['queued', 'investigating', 'drafting'].includes(fresh.status)) {
          await loadRuns();
          return;
        }
      } catch {
        // A transient connection failure is retried without changing the selected run.
      }
      if (!cancelled) timer = window.setTimeout(poll, 220);
    }
    timer = window.setTimeout(poll, 220);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [isRunThinking, publishing, selectedRunId, loadRuns]);

  useEffect(() => {
    if (initialFindingParam) {
      setStartFindingId(initialFindingParam);
    } else if (!startFindingId && findings.length > 0) {
      const preferred =
        findings.find((f) => f.rule_id === 'cis.s3_public_access_block' || f.rule_id === 'dpdp.rule6_public_exposure') ||
        findings[0];
      setStartFindingId(preferred.finding_id);
    }
  }, [initialFindingParam, findings, startFindingId]);

  const selectRun = (runId: string) => {
    setActionErr(null);
    setActionMsg(null);
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('run', runId);
        return next;
      },
      { replace: true }
    );
  };

  const handleStartRun = async () => {
    if (!startFindingId) return;
    setActionBusy('start');
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await startWorkflowRunApi({
        finding_id: startFindingId,
        execution_profile: executionProfile,
        async_mode: true,
        step_delay_sec: 0.30,
      });
      setActionMsg(
        `Started workflow ${res.run.run_id} (template v${res.run.template_version}) for ${res.run.finding_id}.`
      );
      setSelectedRun(res.run);
      selectRun(res.run.run_id);
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Failed to start remediation workflow.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleOwnerDecision = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRun || selectedRun.run_id !== selectedRunId) return;
    const actorToUse =
      ownerActor.trim() ||
      selectedRun.source_ownership?.data_approver ||
      selectedRun.source_ownership?.accountable_owner || '';
    if (!actorToUse) { setActionErr('Enter the accountable owner before recording a decision.'); return; }
    if (!ownerActor.trim()) setOwnerActor(actorToUse);
    setActionBusy('owner');
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await submitWorkflowOwnerDecisionApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
        decision: ownerDecision,
        actor: actorToUse,
        role: ownerRole,
        intended_access: intendedAccess,
        principal: ownerPrincipal || null,
        rationale: ownerRationale,
        repair_input: approvedInput,
        execution_profile: selectedRun.execution_profile === 'ollama' ? 'ollama' : 'rules_only',
        async_mode: true,
        step_delay_sec: 0.30,
      });
      setSelectedRun(res.run);
      setActionMsg(`Owner decision (${ownerDecision}) recorded at revision ${res.run.revision}.`);
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Owner decision failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleApproveReview = async () => {
    if (!selectedRun || !selectedRun.diff_artifact) return;
    setActionBusy('approve');
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await approveWorkflowReviewApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
        reviewer: reviewerName,
        reviewer_role: reviewerRole,
        diff_hash: selectedRun.diff_artifact.diff_hash,
        proposal_digest: selectedRun.diff_artifact.proposal_digest,
        destination_repo: allowlistedRepo || undefined,
      });
      setSelectedRun(res.run);
      setActionMsg(`Frozen diff ${selectedRun.diff_artifact.diff_hash.slice(0, 12)} approved for dispatch.`);
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Review approval failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleCheckGitHubBase = async () => {
    if (!selectedRun) return;
    setActionBusy('github_base');
    setActionErr(null);
    try {
      setGitHubBase({ runId: selectedRun.run_id, result: await checkWorkflowGitHubBaseApi(selectedRun.run_id) });
    } catch (err: any) {
      setActionErr(err?.message || 'Could not read the GitHub base branch.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleScanGitHubBase = async () => {
    const artifact = selectedRun?.diff_artifact;
    if (!selectedRun || !artifact?.repo_owner || !artifact.repo_name) return;
    setActionBusy('scan_github_base');
    setActionErr(null);
    setActionMsg(null);
    const branch = artifact.base_branch || selectedRun.repo_meta?.base_branch || 'main';
    try {
      await scanGithubRepoApi({
        repoUrl: /^ssh:\/\/|^git@github\.com:/i.test(artifact.repo_url ?? '') && artifact.repo_url
          ? artifact.repo_url
          : `https://github.com/${encodeURIComponent(artifact.repo_owner)}/${encodeURIComponent(artifact.repo_name)}.git`,
        branch,
        subpath: selectedRun.repo_meta?.subpath || undefined,
        region: tenant.region,
      });
      const matches = useFindingsStore.getState().findings.filter(f => f.rule_id === selectedRun.rule_id &&
        (selectedRun.resource_address ? f.resource_address === selectedRun.resource_address : f.resource_id === selectedRun.resource_id) &&
        (!selectedRun.resource_name || f.resource_name === selectedRun.resource_name));
      setSelectedRun(null);
      setStartFindingId(matches.length === 1 ? matches[0].finding_id : '');
      setSearchParams(prev => {
        const next = new URLSearchParams(prev);
        next.delete('run');
        next.delete('finding');
        if (matches.length === 1) next.set('finding', matches[0].finding_id);
        return next;
      }, { replace: true });
      setActionMsg(matches.length === 1
        ? `Scanned GitHub ${branch}. The matching finding is selected for a fresh workflow.`
        : `Scanned GitHub ${branch}. Select a finding from the refreshed scan.`);
    } catch (err: any) {
      setActionErr(err?.message || 'Could not scan the GitHub base branch.');
    } finally {
      setActionBusy(null);
    }
  };

  const handlePublish = async (mode: 'draft_pr' | 'local_branch' | 'patch_export') => {
    if (!selectedRun) return;
    setActionBusy(`publish_${mode}`);
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await publishWorkflowDraftApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
        reviewer: reviewerName,
        reviewer_role: reviewerRole,
        publish_mode: mode,
        allowlisted_repo: allowlistedRepo || undefined,
      });
      setSelectedRun(res.run);
      if (res.run.publication?.error && !res.run.publication.pr_url) {
        setActionErr(res.run.publication.error);
      } else setActionMsg(
        res.run.publication?.pr_url
          ? `Draft PR opened: ${res.run.publication.pr_url}`
          : res.run.publication?.branch
          ? `Branch ${res.run.publication.branch} prepared.`
          : 'Local patch exported.'
      );
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Publication failed.');
      const fresh = await getWorkflowRunApi(selectedRun.run_id).catch(() => null);
      if (fresh) {
        setSelectedRun(current => current?.run_id === fresh.run_id ? fresh : current);
        setRuns(current => current.map(run => run.run_id === fresh.run_id ? fresh : run));
      }
    } finally {
      setActionBusy(null);
    }
  };

  const handleVerifySource = async () => {
    if (!selectedRun) return;
    setActionBusy('verify_source');
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await verifyWorkflowSourceApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
      });
      setSelectedRun(res.run);
      setActionMsg(
        res.run.closure?.source_verified
          ? 'Independent clean-checkout re-scan confirmed the targeted finding is removed on the PR commit.'
          : 'Source re-scan still reports the targeted finding.'
      );
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Source verification failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleSyncPr = async () => {
    if (!selectedRun) return;
    setActionBusy('sync_pr');
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await syncWorkflowPrApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
      });
      setSelectedRun(res.run);
      const prSt = res.pr_status;
      if (prSt && prSt.ok === false) {
        setActionErr(prSt.error || 'Could not query GitHub PR status.');
      } else if (res.run.closure?.pr_merged) {
        setActionMsg(
          `PR #${res.run.publication?.pr_number || ''} is merged and verified on ${res.run.publication?.base_branch || 'main'}. Finding removed from Open Problems & Pending Approvals and moved to Fixed / Verified.`
        );
        if (isLocalAgent) {
          await getFindings().catch(() => []);
        }
      } else {
        setActionMsg(
          `Synced PR #${res.run.publication?.pr_number || ''}: ${prSt?.state || 'open'}${prSt?.draft ? ' (draft)' : ''}. Merge on GitHub then re-check to mark finding Fixed.`
        );
      }
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Could not sync GitHub PR status.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleSimulateDeployVerify = async () => {
    if (!selectedRun) return;
    setActionBusy('verify_deploy');
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await verifyWorkflowDeploymentApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
        deployed_commit: selectedRun.publication?.commit_sha || undefined,
        simulated: true,
        actor: reviewerName,
        provider_read: {
          block_public_acls: true,
          block_public_policy: true,
          ignore_public_acls: true,
          restrict_public_buckets: true,
        },
      });
      setSelectedRun(res.run);
      setActionMsg(
        'Simulated deployment verification receipt recorded (replay only). Finding moved to Fixed / Verified.'
      );
      if (isLocalAgent) {
        await getFindings().catch(() => []);
      }
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Deployment verification replay failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleCancel = async () => {
    if (!selectedRun) return;
    setActionBusy('cancel');
    setActionErr(null);
    try {
      const res = await cancelWorkflowRunApi(selectedRun.run_id, {
        expected_revision: selectedRun.revision,
        actor: reviewerName,
        reason: 'Cancelled from operator console',
      });
      setSelectedRun(res.run);
      await loadRuns();
    } catch (err: any) {
      setActionErr(err?.message || 'Could not cancel workflow run.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleInspectEvidence = async (evId: string) => {
    if (!selectedRun || selectedRun.is_simulated) return;
    try {
      const ev = await getWorkflowEvidenceApi(selectedRun.run_id, evId);
      setInspectedEvidence(ev);
    } catch (err: any) {
      setActionErr(err?.message || 'Could not open scoped evidence.');
    }
  };

  const executionProfile = profileChoice ?? (isLocalAgent && ollamaPolicyEnabled && ollamaReady ? 'ollama' : 'rules_only');
  const canApprove = Boolean(
    selectedRun &&
      !selectedRun.is_simulated &&
      selectedRun.status === 'ready_for_review' &&
      selectedRun.verification?.eligible_for_pr &&
      selectedRun.diff_artifact
  );
  const canPublish = Boolean(
    selectedRun &&
      !selectedRun.is_simulated &&
      (selectedRun.status === 'approved' || selectedRun.status === 'branch_pushed') &&
      selectedRun.verification?.eligible_for_pr
  );

  const liveCommitRev = lastScan?.commit || lastScan?.scan_id || '';
  const pinnedRev = selectedRun?.source_revision || '';
  const revMismatch = Boolean(isLocalAgent && pinnedRev && liveCommitRev && pinnedRev !== liveCommitRev && !pinnedRev.startsWith(liveCommitRev));

  const bucketNodeId = selectedRun?.investigation?.affected_resource?.bucket_node_id || '';
  const resourceName = selectedRun?.resource_name || selectedRun?.investigation?.affected_resource?.resource_name || '';
  const checkedBase = githubBase && githubBase.runId === selectedRun?.run_id ? githubBase.result : null;
  const ownsGitHubDestination = Boolean(selectedRun?.diff_artifact?.repo_owner && selectedRun.diff_artifact.repo_name);
  const staleReason = [...(selectedRun?.timeline ?? [])].reverse().find(
    event => event.event === 'base_commit_drifted' || event.event === 'proposal_stale'
  );

  return (
    <div className="w-full space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1.5 max-w-3xl">
          <div className="crumb">
            <Link to="/">Workspace</Link>
            <ChevronRight />
            <span>Workflows</span>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="font-headline text-3xl text-ink tracking-tight font-medium">
              Multi-agent remediation workflows
            </h1>
            {!isLocalAgent || isSimulatedList ? (
              <span className="px-2 py-0.5 rounded border text-[11px] font-medium bg-saffron/15 text-ink border-saffron/40">
                Simulated preview
              </span>
            ) : (
              <span className="px-2 py-0.5 rounded border text-[11px] font-medium bg-verdigris/10 text-verdigris border-verdigris/30">
                Local engine · Real runs
              </span>
            )}
          </div>
          <p className="text-[14px] text-ink-muted">
            Bounded investigation and source/ownership workers, owner intent gate, independent Patch-IR verification,
            frozen diff review, real GitHub draft PR dispatch, and independent PR branch re-scan.
          </p>
        </div>

        <button
          type="button"
          onClick={loadRuns}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {error && (
        <div role="alert" className="p-3 bg-garnet/10 border border-garnet/30 rounded-control text-garnet text-[13px] flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Start a real workflow run from a scanned finding (local_agent only) */}
      {isLocalAgent && (
        <section aria-label="Start remediation workflow" className="p-4 border border-ink-border rounded-panel bg-paper space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-[13.5px] font-semibold text-ink">
              <WorkflowIcon className="w-4 h-4 text-peacock" />
              <span>Start workflow run from a scanned finding</span>
            </div>
            <span className="text-[11.5px] text-ink-muted font-mono">
              Workspace: {workspaceId ? workspaceId.slice(0, 12) : 'no-scan'}
            </span>
          </div>

          {findings.length === 0 ? (
            <p className="text-[13px] text-ink-muted">
              No findings in the current workspace yet. Connect a Terraform folder or GitHub repository from{' '}
              <Link to="/connections" className="text-peacock hover:underline font-medium">
                Connections
              </Link>{' '}
              and run a scan first.
            </p>
          ) : (
            <div className="flex flex-wrap items-end gap-3">
              <label className="flex-1 min-w-[260px] space-y-1 text-[12px] text-ink-muted">
                <span>Finding</span>
                <select
                  value={startFindingId}
                  onChange={(e) => setStartFindingId(e.target.value)}
                  className="w-full px-2.5 py-2 bg-paper border border-ink-border rounded-control text-xs text-ink"
                >
                  {findings.map((f: iamFindings) => (
                    <option key={f.finding_id} value={f.finding_id}>
                      {f.finding_id} · {f.rule_id} · {f.resource_name || f.resource_id}
                    </option>
                  ))}
                </select>
              </label>

              <label className="w-60 space-y-1 text-[12px] text-ink-muted">
                <span>Drafting profile</span>
                <select
                  value={executionProfile}
                  onChange={(e) => setProfileChoice(e.target.value as 'rules_only' | 'ollama')}
                  className="w-full px-2.5 py-2 bg-paper border border-ink-border rounded-control text-xs text-ink"
                >
                  <option value="rules_only">Rules-only (T0 deterministic template)</option>
                  <option value="ollama">
                    Hybrid AI agents (local Ollama){' '}
                    {!ollamaPolicyEnabled ? '· disabled by env' : ollamaReady ? '· ' + (reasoningModel || 'S3 specialist ready') : '· offline/fallback'}
                  </option>
                </select>
              </label>

              <button
                type="button"
                disabled={!startFindingId || actionBusy !== null}
                onClick={handleStartRun}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-control bg-peacock text-paper text-xs font-semibold hover:bg-peacock-hover disabled:opacity-50"
              >
                <Play className="w-3.5 h-3.5" />
                <span>{actionBusy === 'start' ? 'Starting...' : 'Run workflow'}</span>
              </button>
            </div>
          )}
        </section>
      )}

      {actionMsg && (
        <div role="status" className="p-3 bg-verdigris/10 border border-verdigris/30 rounded-control text-verdigris text-[13px] font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 flex-shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}
      {actionErr && (
        <div role="alert" className="p-3 bg-garnet/10 border border-garnet/30 rounded-control text-garnet text-[13px] font-medium flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 flex-shrink-0" />
          <span>{actionErr}</span>
        </div>
      )}

      {/* Main Two-Pane Run List + Persistent Drilldown */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left: Run List */}
        <div className="lg:col-span-4 border border-ink-border rounded-panel bg-paper overflow-hidden">
          <div className="px-4 py-3 border-b border-ink-border/60 flex items-center justify-between">
            <span className="text-[13px] font-semibold text-ink">Workflow runs ({runs.length})</span>
            <span className="text-[11px] font-mono text-ink-muted">Pinned versions</span>
          </div>
          {runs.length === 0 ? (
            <div className="p-6 text-center text-[13px] text-ink-muted">
              No workflow runs recorded in this workspace yet. Select a finding above to start one.
            </div>
          ) : (
            <div className="divide-y divide-ink-border/50 max-h-[680px] overflow-y-auto">
              {runs.map((r) => {
                const active = r.run_id === selectedRunId;
                return (
                  <button
                    key={r.run_id}
                    type="button"
                    onClick={() => selectRun(r.run_id)}
                    className={`w-full text-left px-4 py-3 transition-colors space-y-1.5 ${
                      active ? 'bg-peacock/10 border-l-4 border-l-peacock' : 'hover:bg-mist/60'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[11.5px] text-ink font-semibold truncate">{r.run_id}</span>
                      <StatusPill status={active ? selectedRun?.status ?? r.status : r.status} />
                    </div>
                    <p className="text-[13px] font-medium text-ink truncate">
                      {r.resource_name || r.finding_id}
                    </p>
                    <p className="font-mono text-[11px] text-ink-muted truncate">
                      {r.rule_id} · rev {(r.source_revision || '').slice(0, 10) || 'local'} · ws {(r.workspace_id || '').slice(0, 8)}
                    </p>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-faint">
                      <span>{r.owner_decision?.actor || r.source_ownership?.accountable_owner || 'Unassigned'}</span>
                      <span>
                        {r.is_simulated ? 'Simulated' : 'Real'} · {timeAgo(r.updated_at)}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Right: Run Detail Drilldown */}
        <div className="lg:col-span-8 space-y-5">
          {detailLoading && !selectedRun ? (
            <div className="p-8 border border-ink-border rounded-panel bg-paper text-center text-[13px] text-ink-muted">
              Loading workflow run...
            </div>
          ) : !selectedRun ? (
            <div className="p-8 border border-ink-border rounded-panel bg-paper text-center text-[13px] text-ink-muted">
              Select a workflow run from the list to inspect specialist evidence, owner decision, exact diff, and PR status.
            </div>
          ) : (
            <div className="space-y-5">
              {/* Header & Scoped Graph/Inventory Links */}
              <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[12px] text-ink font-semibold">{selectedRun.run_id}</span>
                    <StatusPill status={selectedRun.status} />
                    <span className="px-2 py-0.5 rounded border border-ink-border text-[11px] font-mono text-ink-muted">
                      {selectedRun.template_id} v{selectedRun.template_version} · rev {selectedRun.revision}
                    </span>
                    <span className="px-2 py-0.5 rounded border border-ink-border text-[11px] text-ink-muted">
                      {selectedRun.is_simulated ? 'Simulated scenario' : `Profile: ${selectedRun.execution_profile}`}
                    </span>
                  </div>
                  {!selectedRun.is_simulated && !['cancelled', 'deployment_verified'].includes(selectedRun.status) && (
                    <button
                      type="button"
                      onClick={handleCancel}
                      disabled={actionBusy !== null}
                      className="text-[11.5px] text-garnet hover:underline font-medium"
                    >
                      Cancel run
                    </button>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="font-headline text-xl text-ink font-medium">
                      {selectedRun.resource_name || selectedRun.finding_id}
                    </h2>
                    <p className="text-[12.5px] text-ink-muted font-mono">
                      {selectedRun.finding_id} · {selectedRun.rule_id} · {selectedRun.resource_address || selectedRun.resource_id}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      to={`/map?${new URLSearchParams({
                        ...(bucketNodeId ? { node: bucketNodeId } : {}),
                        ...(pinnedRev ? { pinned_rev: pinnedRev } : {}),
                      }).toString()}`}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-medium text-peacock"
                    >
                      <Network className="w-3.5 h-3.5" />
                      <span>Open in Graph</span>
                    </Link>
                    <Link
                      to={`/inventory?${new URLSearchParams({
                        ...(resourceName ? { q: resourceName } : {}),
                        ...(pinnedRev ? { pinned_rev: pinnedRev } : {}),
                      }).toString()}`}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-medium text-peacock"
                    >
                      <Search className="w-3.5 h-3.5" />
                      <span>Open in Inventory</span>
                    </Link>
                  </div>
                </div>

                {revMismatch && (
                  <div className="p-2.5 bg-saffron/15 border border-saffron/40 rounded-control text-[12px] text-ink">
                    Pinned workflow revision <code className="font-mono">{pinnedRev.slice(0, 12)}</code> differs from the
                    current live workspace scan <code className="font-mono">{liveCommitRev.slice(0, 12)}</code>.
                  </div>
                )}

                {selectedRun.status === 'stale' && (
                  <div role="status" className="p-2.5 bg-garnet/10 border border-garnet/30 rounded-control text-[12px] text-garnet space-y-1">
                    <p className="font-semibold">Publication blocked</p>
                    <p>{staleReason?.detail || 'The reviewed base commit or diff changed.'}</p>
                    <p>{staleReason?.event === 'base_commit_drifted'
                      ? 'Scan the current destination branch, start a fresh run, and approve its diff before opening a draft PR.'
                      : 'Refresh the proposal and review the new diff before dispatch.'}</p>
                    {ownsGitHubDestination && staleReason?.event === 'base_commit_drifted' && (
                      <button type="button" onClick={handleScanGitHubBase} disabled={actionBusy !== null}
                        className="inline-flex items-center gap-1.5 rounded-control border border-garnet/30 bg-paper px-3 py-1.5 font-semibold disabled:opacity-50">
                        <RefreshCw className="h-3.5 w-3.5" />
                        {actionBusy === 'scan_github_base' ? 'Scanning GitHub...' : 'Scan GitHub base'}
                      </button>
                    )}
                  </div>
                )}
                {selectedRun.status === 'failed' && selectedRun.worker_error && (
                  <div role="alert" className="p-2.5 bg-garnet/10 border border-garnet/30 rounded-control text-[12px] text-garnet">
                    Worker failure / timeout: {selectedRun.worker_error}
                  </div>
                )}
                {selectedRun.status === 'cancelled' && selectedRun.publication?.completed_after_cancel && (
                  <div role="status" className="p-2.5 bg-saffron/15 border border-saffron/40 rounded-control text-[12px] text-ink">
                    Run was cancelled while publication was in flight; late remote receipt was recorded ({selectedRun.publication.pr_url || selectedRun.publication.branch}).
                  </div>
                )}

                {/* Explicit Closure Progress Strip */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1">
                  <div className={`p-2.5 rounded-control border text-[12px] ${selectedRun.publication?.pr_url ? 'border-peacock/40 bg-peacock/5' : 'border-ink-border/60 bg-mist/40'}`}>
                    <div className="font-semibold text-ink flex items-center gap-1.5">
                      <GitPullRequest className="w-3.5 h-3.5 text-peacock" />
                      <span>{selectedRun.publication?.pr_url ? 'Draft PR opened' : 'Draft PR'}</span>
                    </div>
                    <p className="text-[11px] text-ink-muted mt-0.5">
                      {selectedRun.publication?.pr_url
                        ? `PR #${selectedRun.publication.pr_number || ''} (${selectedRun.publication.draft ? 'draft=true' : 'open'})`
                        : selectedRun.status === 'stale'
                        ? 'Blocked by stale proposal'
                        : selectedRun.publication?.branch_pushed
                        ? 'Branch pushed. Draft PR pending.'
                        : 'Pending review & dispatch'}
                    </p>
                    {selectedRun.publication?.error && !selectedRun.publication.pr_url && (
                      <p className="mt-1 text-[11px] text-garnet">{selectedRun.publication.error}</p>
                    )}
                  </div>
                  <div className={`p-2.5 rounded-control border text-[12px] ${selectedRun.closure?.source_verified ? 'border-verdigris/40 bg-verdigris/5' : 'border-ink-border/60 bg-mist/40'}`}>
                    <div className="font-semibold text-ink flex items-center gap-1.5">
                      <ShieldCheck className="w-3.5 h-3.5 text-verdigris" />
                      <span>Source verified</span>
                    </div>
                    <p className="text-[11px] text-ink-muted mt-0.5">
                      {selectedRun.closure?.pr_merged
                        ? `PR #${selectedRun.publication?.pr_number || ''} merged onto ${selectedRun.publication?.base_branch || 'main'}`
                        : selectedRun.closure?.source_verified
                        ? `PR commit ${(selectedRun.closure.source_verification?.commit_sha || '').slice(0, 10)} re-scanned clean`
                        : 'Pending clean-checkout re-scan of PR commit'}
                    </p>
                  </div>
                  <div className={`p-2.5 rounded-control border text-[12px] ${selectedRun.closure?.deployment_verified ? 'border-forest/40 bg-forest/5' : 'border-ink-border/60 bg-mist/40'}`}>
                    <div className="font-semibold text-ink flex items-center gap-1.5">
                      <CheckCircle2 className="w-3.5 h-3.5 text-forest" />
                      <span>Deployment verified</span>
                    </div>
                    <p className="text-[11px] text-ink-muted mt-0.5">
                      {selectedRun.closure?.deployment_verified
                        ? selectedRun.closure?.deployment_receipt?.simulated
                          ? 'Simulated deployment receipt (replay)'
                          : 'Verified via authorized provider read'
                        : 'Pending live deployment & fresh provider read'}
                    </p>
                  </div>
                </div>

              </div>

              <AgentRunActivity run={selectedRun} running={isRunThinking} />

              {/* Investigation and source evidence */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-2.5">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[13px] font-semibold text-ink">1a. Investigation worker</h3>
                    <StatusPill status={selectedRun.investigation?.status || 'pending'} />
                  </div>
                  <div className="space-y-1.5 text-[12px]">
                    {(selectedRun.investigation?.observations || []).map((obs) => (
                      <div key={obs.id} className="p-2 bg-mist/50 rounded-control border border-ink-border/40">
                        <div className="flex items-center justify-between text-[11px] font-mono text-ink-muted">
                          <span>{obs.kind}</span>
                          <span>{obs.citation}</span>
                        </div>
                        <p className="text-ink mt-0.5">{obs.detail}</p>
                      </div>
                    ))}
                  </div>
                  {(selectedRun.investigation?.model_relationships || []).length > 0 && (
                    <div className="text-[11.5px] text-ink-muted space-y-1">
                      <p className="font-semibold text-ink">Modeled graph relationships</p>
                      {selectedRun.investigation!.model_relationships!.map((rel, i) => (
                        <div key={i} className="font-mono text-[11px]">
                          [{rel.evidence_kind}] {rel.source_label} —({rel.etype})→ {selectedRun.resource_name}
                        </div>
                      ))}
                    </div>
                  )}
                  {(selectedRun.investigation?.unknowns || []).length > 0 && (
                    <div className="text-[11.5px] text-saffron-dark space-y-0.5">
                      <p className="font-semibold">Explicit unknowns</p>
                      {selectedRun.investigation!.unknowns!.map((u, i) => (
                        <p key={i}>• {u}</p>
                      ))}
                    </div>
                  )}
                  {selectedRun.investigation?.evidence_id && !selectedRun.is_simulated && (
                    <button
                      type="button"
                      onClick={() => handleInspectEvidence(selectedRun.investigation!.evidence_id!)}
                      className="text-[11.5px] text-peacock hover:underline font-medium"
                    >
                      Inspect scoped evidence ({selectedRun.investigation.evidence_id})
                    </button>
                  )}
                </div>

                <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-2.5">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[13px] font-semibold text-ink">1b. Source & ownership worker</h3>
                    <StatusPill status={selectedRun.source_ownership?.authority_status || selectedRun.source_ownership?.status || 'pending'} />
                  </div>
                  <dl className="text-[12px] space-y-1">
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-muted">Environment</dt>
                      <dd className="font-mono text-ink">{selectedRun.source_ownership?.environment || 'unknown'}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-muted">Accountable owner</dt>
                      <dd className="font-mono text-ink">{selectedRun.source_ownership?.accountable_owner || 'missing'}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-muted">CODEOWNERS (reviewer only)</dt>
                      <dd className="font-mono text-ink">
                        {(selectedRun.source_ownership?.code_reviewers || []).join(', ') || 'none'}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-muted">Intended access</dt>
                      <dd className="font-mono text-ink">{selectedRun.source_ownership?.intended_access || 'unspecified'}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-muted">Approved reader(s)</dt>
                      <dd className="font-mono text-ink">
                        {(selectedRun.source_ownership?.approved_service_readers || []).join(', ') || 'none'}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-muted">Source file</dt>
                      <dd className="font-mono text-ink truncate max-w-[220px]" title={selectedRun.source_ownership?.source_mapping?.rel_path || ''}>
                        {selectedRun.source_ownership?.source_mapping?.rel_path || 'unmapped'}
                      </dd>
                    </div>
                  </dl>
                  {(selectedRun.source_ownership?.uncertainty_reasons || []).length > 0 && (
                    <div className="text-[11.5px] text-saffron-dark space-y-0.5">
                      <p className="font-semibold">Mapping & authority notes</p>
                      {selectedRun.source_ownership!.uncertainty_reasons!.map((u, i) => (
                        <p key={i}>• {u}</p>
                      ))}
                    </div>
                  )}
                  {selectedRun.source_ownership?.evidence_id && !selectedRun.is_simulated && (
                    <button
                      type="button"
                      onClick={() => handleInspectEvidence(selectedRun.source_ownership!.evidence_id!)}
                      className="text-[11.5px] text-peacock hover:underline font-medium"
                    >
                      Inspect scoped evidence ({selectedRun.source_ownership.evidence_id})
                    </button>
                  )}
                </div>
              </div>

              {inspectedEvidence && (
                <div className="p-3 border border-peacock/40 rounded-control bg-paper space-y-1.5 text-[12px]">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-ink">{inspectedEvidence.title}</span>
                    <button type="button" onClick={() => setInspectedEvidence(null)} className="text-peacock hover:underline">
                      Close
                    </button>
                  </div>
                  <pre className="p-2 bg-mist rounded text-[11px] font-mono overflow-auto max-h-48">
                    {JSON.stringify(inspectedEvidence.data, null, 2)}
                  </pre>
                </div>
              )}

              {/* 2. Owner Intent Decision */}
              <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-[13.5px] font-semibold text-ink flex items-center gap-2">
                    <UserCheck className="w-4 h-4 text-peacock" />
                    <span>2. Evidence join & owner intent decision</span>
                  </h3>
                  {selectedRun.owner_decision && (
                    <span className="font-mono text-[11px] text-ink-muted">
                      Recorded: {selectedRun.owner_decision.decision} by {selectedRun.owner_decision.actor}
                    </span>
                  )}
                </div>

                {selectedRun.join_summary?.owner_question && (
                  <p className="text-[12.5px] text-ink bg-mist/60 p-2.5 rounded-control border border-ink-border/50">
                    {selectedRun.join_summary.owner_question.question}
                  </p>
                )}

                {!selectedRun.is_simulated &&
                  (selectedRun.status === 'queued' || selectedRun.status === 'investigating') && (
                    <div className="flex items-center gap-2 p-2.5 rounded-control border border-peacock/30 bg-peacock/5 text-[12px] text-peacock">
                      <Loader2 className="w-3.5 h-3.5 animate-spin flex-shrink-0" />
                      <span>Waiting for the investigation and ownership checks to finish.</span>
                    </div>
                  )}

                {!selectedRun.is_simulated &&
                  ![
                    'queued',
                    'investigating',
                    'drafting',
                    'cancelled',
                    'branch_pushed',
                    'draft_pr_opened',
                    'source_verified',
                    'deployment_verified',
                  ].includes(selectedRun.status) && selectedRun.run_id === selectedRunId && selectedRun.join_summary?.owner_question && (
                  <form onSubmit={handleOwnerDecision} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 text-[12px]">
                    <label className="space-y-1">
                      <span className="text-ink-muted">Owner / test actor</span>
                      <input
                        type="text"
                        value={ownerActor}
                        onChange={(e) => setOwnerActor(e.target.value)}
                        placeholder="e.g. data-owner@company.example"
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-ink-muted">Decision</span>
                      <select
                        value={ownerDecision}
                        onChange={(e) => setOwnerDecision(e.target.value as any)}
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      >
                        <option value="confirmed">Confirmed (proceed to repair drafting)</option>
                        <option value="rejected">Rejected (block repair)</option>
                        <option value="disputed">Disputed (hold for resolution)</option>
                        <option value="unknown">Unknown (remain awaiting owner)</option>
                      </select>
                    </label>
                    <label className="space-y-1">
                      <span className="text-ink-muted">Intended access</span>
                      <select
                        value={intendedAccess}
                        onChange={(e) => setIntendedAccess(e.target.value)}
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      >
                        <option value="private">Private (with approved internal reader)</option>
                        <option value="public">Public (intentionally public website/assets)</option>
                      </select>
                    </label>
                    <label className="space-y-1">
                      <span className="text-ink-muted">Protected service reader principal</span>
                      <input
                        type="text"
                        value={ownerPrincipal}
                        onChange={(e) => setOwnerPrincipal(e.target.value)}
                        placeholder="Optional IAM role name"
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-ink-muted">Rationale</span>
                      <input
                        type="text"
                        value={ownerRationale}
                        onChange={(e) => setOwnerRationale(e.target.value)}
                        placeholder="e.g. Service read role required for pipeline"
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      />
                    </label>
                    {selectedRun.join_summary.owner_question.repair_input_label && (
                      <label className="sm:col-span-2 space-y-1">
                        <span className="text-ink-muted">{selectedRun.join_summary.owner_question.repair_input_label}</span>
                        <input type="text" value={approvedInput} onChange={(event) => setApprovedInput(event.target.value)}
                          maxLength={150} className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs" />
                      </label>
                    )}
                    <div className="flex items-end">
                      <button
                        type="submit"
                        disabled={actionBusy !== null}
                        className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-control bg-peacock text-paper text-xs font-semibold hover:bg-peacock-hover disabled:opacity-50"
                      >
                        <span>{actionBusy === 'owner' ? 'Drafting & verifying…' : (selectedRun.status === 'failed' || selectedRun.candidate?.abstention_kind === 'model_unavailable') ? 'Retry drafting' : 'Record owner decision'}</span>
                        <ArrowRight className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </form>
                )}
              </div>

              {/* 3. Side-by-Side Obligations, Exact Diff & Independent Verification */}
              {(selectedRun.obligations || selectedRun.candidate || selectedRun.diff_artifact) && (
                <div id="workflow-candidate" className="scroll-mt-20 p-4 border border-ink-border rounded-panel bg-paper space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-[13.5px] font-semibold text-ink flex items-center gap-2">
                      <Cpu className="w-4 h-4 text-peacock" />
                      <span>3. Candidate repair, independent obligations & exact diff</span>
                    </h3>
                    {selectedRun.candidate && (
                      <span className="font-mono text-[11px] text-ink-muted">
                        {selectedRun.candidate.tier_used} · {selectedRun.candidate.generator_model}
                        {selectedRun.candidate.model_metadata?.model_digest
                          ? ` (${selectedRun.candidate.model_metadata.model_digest.slice(0, 12)})`
                          : ''}
                      </span>
                    )}
                  </div>

                  {selectedRun.candidate?.fallback_reason && (
                    <div className="p-2.5 bg-saffron/15 border border-saffron/40 rounded-control text-[12px] text-ink">
                      Model fallback: {selectedRun.candidate.fallback_reason}
                    </div>
                  )}

                  {selectedRun.candidate?.abstained && (
                    <div className="p-3 bg-saffron/15 border border-saffron/40 rounded-control text-[12.5px] text-ink space-y-1">
                      <p className="font-semibold">
                        Structured abstention ({selectedRun.candidate.abstention_kind || 'out_of_contract'})
                      </p>
                      <p>{selectedRun.candidate.reason}</p>
                    </div>
                  )}

                  {selectedRun.candidate?.rag_trace && (
                    <div className="p-3 bg-mist/40 border border-ink-border/60 rounded-control text-[12px] space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-ink">
                          Scoped retrieval references ({selectedRun.candidate.rag_trace.corpus_version})
                        </span>
                        <span className="font-mono text-[11px] text-ink-muted">
                          {(selectedRun.candidate.rag_trace.admitted || []).length} admitted · {(selectedRun.candidate.rag_trace.rejected || []).length} filtered
                        </span>
                      </div>
                      {(selectedRun.candidate.rag_trace.admitted || []).map((doc: any) => (
                        <div key={doc.doc_id} className="p-2 bg-paper border border-ink-border/40 rounded text-[11.5px]">
                          <p className="font-medium text-ink">
                            {doc.title} <span className="font-mono text-[10.5px] text-ink-muted">({doc.doc_id} v{doc.version})</span>
                          </p>
                          <p className="text-ink-muted mt-0.5">{doc.excerpt}</p>
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Obligations Side-by-Side */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {(selectedRun.obligations || []).map((ob) => (
                      <div key={ob.id} className="p-3 rounded-control border border-ink-border/60 bg-mist/30 space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-[11.5px] font-semibold text-ink">{ob.id}</span>
                          <div className="flex items-center gap-1.5">
                            {ob.basis && (
                              <span className="text-[10.5px] font-mono text-ink-muted">{ob.basis}</span>
                            )}
                            <span className={`px-1.5 py-0.5 rounded border text-[10.5px] font-medium ${OBLIGATION_TONE[ob.status] || OBLIGATION_TONE.pending}`}>
                              {ob.status}
                            </span>
                          </div>
                        </div>
                        <p className="text-[12px] text-ink">{ob.description}</p>
                        {ob.detail && <p className="text-[11px] text-ink-muted">{ob.detail}</p>}
                      </div>
                    ))}
                  </div>

                  {/* Exact Frozen Diff */}
                  {selectedRun.diff_artifact && (
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-ink-muted font-mono">
                        <span>
                          Files: {selectedRun.diff_artifact.tracked_files.join(', ')} · Base:{' '}
                          {selectedRun.diff_artifact.base_branch || 'main'}@
                          {(selectedRun.diff_artifact.base_sha || '').slice(0, 10) || 'HEAD'}
                        </span>
                        <span>Diff SHA-256: {selectedRun.diff_artifact.diff_hash.slice(0, 16)}</span>
                      </div>
                      <pre className="p-3 bg-ink text-paper rounded-control text-[11px] font-mono overflow-auto max-h-72 whitespace-pre">
                        {selectedRun.diff_artifact.diff_text}
                      </pre>
                    </div>
                  )}

                  {/* Verification reasons */}
                  {(selectedRun.verification?.reasons || []).length > 0 && (
                    <div className="p-2.5 bg-garnet/10 border border-garnet/30 rounded-control text-[12px] text-garnet space-y-0.5">
                      {selectedRun.verification!.reasons!.map((r, i) => (
                        <p key={i}>• {r}</p>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* 4. Human Review, Draft PR Dispatch & Independent Verification */}
              {!selectedRun.is_simulated && (
                <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-4">
                  <h3 className="text-[13.5px] font-semibold text-ink flex items-center gap-2">
                    <GitPullRequest className="w-4 h-4 text-peacock" />
                    <span>4. Human review, Draft PR publication & independent re-scan</span>
                  </h3>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-[12px]">
                    <label className="space-y-1">
                      <span className="text-ink-muted">Reviewer</span>
                      <input
                        type="text"
                        value={reviewerName}
                        onChange={(e) => setReviewerName(e.target.value)}
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-ink-muted">App role</span>
                      <select
                        value={reviewerRole}
                        onChange={(e) => setReviewerRole(e.target.value)}
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink"
                      >
                        <option value="security_reviewer">security_reviewer</option>
                        <option value="security_lead">security_lead</option>
                        <option value="viewer">viewer (read-only — blocked from publish)</option>
                      </select>
                    </label>
                    <label className="space-y-1">
                      <span className="text-ink-muted">Allowlisted destination (owner/repo)</span>
                      <input
                        type="text"
                        value={allowlistedRepo}
                        onChange={(e) => setAllowlistedRepo(e.target.value)}
                        placeholder="owner/repository"
                        className="w-full px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink font-mono"
                      />
                    </label>
                  </div>

                  {ownsGitHubDestination && (canApprove || canPublish) && (
                    <div className="flex flex-wrap items-center gap-2 rounded-control border border-ink-border bg-mist/30 p-2.5 text-xs">
                      <span className="font-medium text-ink">GitHub {selectedRun.diff_artifact?.base_branch || 'main'}</span>
                      {checkedBase && (
                        <span role="status" className={checkedBase.matches ? 'text-verdigris' : 'text-garnet'}>
                          {checkedBase.matches
                            ? `GitHub matches the reviewed commit ${checkedBase.pinned_sha.slice(0, 12)}.`
                            : `Scanned ${checkedBase.pinned_sha.slice(0, 12)}. GitHub is at ${checkedBase.remote_sha.slice(0, 12)}.`}
                        </span>
                      )}
                      <button type="button" disabled={actionBusy !== null} onClick={handleCheckGitHubBase}
                        className="font-semibold text-peacock hover:underline disabled:opacity-50">
                        {actionBusy === 'github_base' ? 'Checking GitHub...' : 'Check GitHub base'}
                      </button>
                      {checkedBase?.matches === false && (
                        <button type="button" disabled={actionBusy !== null} onClick={handleScanGitHubBase}
                          className="font-semibold text-peacock hover:underline disabled:opacity-50">
                          {actionBusy === 'scan_github_base' ? 'Scanning GitHub...' : 'Scan GitHub base'}
                        </button>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-2.5">
                    {canApprove && (
                      <button
                        type="button"
                        disabled={actionBusy !== null}
                        onClick={handleApproveReview}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-control bg-peacock text-paper text-xs font-semibold hover:bg-peacock-hover disabled:opacity-50"
                      >
                        <Lock className="w-3.5 h-3.5" />
                        <span>{actionBusy === 'approve' ? 'Recording...' : 'Approve frozen diff'}</span>
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={!canPublish || checkedBase?.matches === false || actionBusy !== null}
                      onClick={() => handlePublish('draft_pr')}
                      title={!canPublish ? 'Requires passing verification and frozen diff approval first' : 'Push isolated branch and open real GitHub Draft PR'}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-control bg-forest text-paper text-xs font-semibold hover:opacity-95 disabled:opacity-40"
                    >
                      <GitPullRequest className="w-3.5 h-3.5" />
                      <span>
                        {actionBusy === 'publish_draft_pr'
                          ? 'Publishing Draft PR...'
                          : selectedRun.status === 'branch_pushed'
                          ? 'Retry / Reconcile Draft PR'
                          : 'Open GitHub Draft PR'}
                      </span>
                    </button>

                    <button
                      type="button"
                      disabled={!canPublish || actionBusy !== null}
                      onClick={() => handlePublish('local_branch')}
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink disabled:opacity-40"
                    >
                      <GitBranch className="w-3.5 h-3.5 text-peacock" />
                      <span>Create local branch</span>
                    </button>

                    <button
                      type="button"
                      disabled={!canPublish || actionBusy !== null}
                      onClick={() => handlePublish('patch_export')}
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink disabled:opacity-40"
                    >
                      <FileCode2 className="w-3.5 h-3.5 text-peacock" />
                      <span>Export .patch</span>
                    </button>

                    {(selectedRun.status === 'draft_pr_opened' ||
                      selectedRun.status === 'branch_pushed' ||
                      selectedRun.status === 'source_verified') && (
                      <button
                        type="button"
                        disabled={actionBusy !== null}
                        onClick={handleVerifySource}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-control bg-peacock text-paper text-xs font-semibold hover:bg-peacock-hover disabled:opacity-50"
                      >
                        <ShieldCheck className="w-3.5 h-3.5" />
                        <span>
                          {actionBusy === 'verify_source'
                            ? 'Re-scanning PR commit...'
                            : selectedRun.status === 'source_verified'
                            ? 'Re-verify PR branch (re-scan)'
                            : 'Verify PR branch (re-scan)'}
                        </span>
                      </button>
                    )}

                    {selectedRun.publication?.pr_number && (
                      <button
                        type="button"
                        disabled={actionBusy !== null}
                        onClick={handleSyncPr}
                        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-control border border-peacock/40 bg-peacock/10 hover:bg-peacock/15 text-xs font-semibold text-peacock disabled:opacity-50"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${actionBusy === 'sync_pr' ? 'animate-spin' : ''}`} />
                        <span>
                          {actionBusy === 'sync_pr'
                            ? 'Checking GitHub PR...'
                            : selectedRun.closure?.pr_merged
                            ? 'Re-check merged PR'
                            : 'Check PR Merge Status'}
                        </span>
                      </button>
                    )}

                    {selectedRun.status === 'source_verified' && (
                      <button
                        type="button"
                        disabled={actionBusy !== null}
                        onClick={handleSimulateDeployVerify}
                        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-ink disabled:opacity-50"
                      >
                        <Clock className="w-3.5 h-3.5 text-peacock" />
                        <span>Simulate deployment verification (replay)</span>
                      </button>
                    )}
                  </div>

                  {/* Persisted Publication Receipt */}
                  {selectedRun.publication && (
                    <div className="p-3 bg-mist/40 border border-ink-border rounded-control text-[12.5px] space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-ink">
                          {selectedRun.closure?.pr_merged
                            ? `PR #${selectedRun.publication.pr_number || ''} merged onto ${selectedRun.publication.base_branch || 'main'}`
                            : selectedRun.publication.pr_url
                            ? `Draft PR #${selectedRun.publication.pr_number || ''} opened`
                            : selectedRun.publication.branch_pushed
                            ? 'Branch pushed (PR pending)'
                            : 'Local artifact prepared'}
                        </span>
                        <div className="flex items-center gap-1.5">
                          {selectedRun.closure?.pr_merged ? (
                            <span className="px-1.5 py-0.5 rounded border border-verdigris/40 bg-verdigris/15 text-verdigris text-[11px] font-mono">
                              merged · fixed
                            </span>
                          ) : (
                            selectedRun.publication.draft && (
                              <span className="px-1.5 py-0.5 rounded border border-peacock/30 bg-peacock/10 text-peacock text-[11px] font-mono">
                                draft=true
                              </span>
                            )
                          )}
                        </div>
                      </div>
                      {selectedRun.closure?.pr_merged && (
                        <p className="text-[12px] text-verdigris font-medium">
                          PR merged &amp; base branch verified clean — this finding has been moved from Open Problems &amp; Pending Approvals to{' '}
                          <Link to="/approvals?tab=verified" className="underline">
                            Fixed / Verified
                          </Link>
                          .
                        </p>
                      )}
                      {selectedRun.publication.branch && (
                        <p className="font-mono text-[11.5px] text-ink-muted">
                          Branch: {selectedRun.publication.branch} @ {(selectedRun.publication.commit_sha || '').slice(0, 12)} →{' '}
                          {selectedRun.publication.base_branch}
                        </p>
                      )}
                      {selectedRun.publication.pr_url && (
                        <a
                          href={selectedRun.publication.pr_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1.5 text-peacock font-semibold hover:underline"
                        >
                          <span>{selectedRun.publication.pr_url}</span>
                          <ExternalLink className="w-3.5 h-3.5" />
                        </a>
                      )}
                      {selectedRun.publication.error && (
                        <p className="text-garnet text-[12px]">{selectedRun.publication.error}</p>
                      )}
                    </div>
                  )}

                  {/* Source Verification Receipt */}
                  {selectedRun.closure?.source_verification && (
                    <div className="p-3 bg-verdigris/10 border border-verdigris/30 rounded-control text-[12px] text-ink space-y-1">
                      <p className="font-semibold text-verdigris">
                        Independent clean-checkout PR re-scan: targeted finding removed ={' '}
                        {String(selectedRun.closure.source_verification.targeted_finding_removed)}
                      </p>
                      <p className="font-mono text-[11px] text-ink-muted">
                        Commit: {selectedRun.closure.source_verification.commit_sha} · OPA used:{' '}
                        {String(selectedRun.closure.source_verification.opa_used)} · Live deployment verification remains pending.
                      </p>
                    </div>
                  )}

                  {/* Deployment Verification Receipt */}
                  {selectedRun.closure?.deployment_receipt && (
                    <div
                      className={`p-3 rounded-control border text-[12px] space-y-1 ${
                        selectedRun.closure.deployment_verified
                          ? 'bg-forest/10 border-forest/30 text-ink'
                          : 'bg-garnet/10 border-garnet/30 text-garnet'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold">
                          {selectedRun.closure.deployment_verified
                            ? 'Deployment verification recorded'
                            : 'Deployment verification failed / reopened'}
                        </span>
                        <span className="px-1.5 py-0.5 rounded border border-ink-border text-[10.5px] font-mono bg-paper text-ink">
                          {selectedRun.closure.deployment_receipt.simulated ? 'SIMULATED REPLAY' : 'AUTHORIZED LIVE READ'}
                        </span>
                      </div>
                      <p className="font-mono text-[11px] text-ink-muted">
                        Commit: {selectedRun.closure.deployment_receipt.deployed_commit || 'n/a'} · Actor:{' '}
                        {selectedRun.closure.deployment_receipt.actor || 'operator'} · At:{' '}
                        {selectedRun.closure.deployment_receipt.verified_at || ''}
                      </p>
                      {selectedRun.closure.deployment_receipt.reason && (
                        <p className="text-[11.5px]">{selectedRun.closure.deployment_receipt.reason}</p>
                      )}
                    </div>
                  )}
                </div>
              )}

              {/* 5. Specialist Task Leases, Outbox Effects & Audit Timeline */}
              {((selectedRun.tasks || []).length > 0 || (selectedRun.effects || []).length > 0) && (
                <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-3">
                  <h3 className="text-[13px] font-semibold text-ink">Worker tasks &amp; publication outbox</h3>
                  {(selectedRun.tasks || []).length > 0 && (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11.5px]">
                      {selectedRun.tasks!.map((t: any) => (
                        <div key={t.task_id} className="p-2 rounded-control border border-ink-border/50 bg-mist/30 space-y-0.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono font-semibold text-ink">{t.node_id} (attempt {t.attempt})</span>
                            <StatusPill status={t.status} />
                          </div>
                          <p className="font-mono text-[10.5px] text-ink-muted">
                            lease: {t.lease_owner || 'coordinator'} · exp rev {t.expected_run_revision}
                          </p>
                          {(t.result?.timeout_reason || t.result?.error) && (
                            <p className="text-garnet text-[11px]">{t.result.timeout_reason || t.result.error}</p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                  {(selectedRun.effects || []).length > 0 && (
                    <div className="space-y-1.5 text-[11.5px]">
                      {selectedRun.effects!.map((eff: any) => (
                        <div key={eff.effect_id} className="p-2 rounded-control border border-ink-border/50 bg-mist/20 flex flex-wrap items-center justify-between gap-2">
                          <span className="font-mono text-ink">
                            {eff.kind} · {eff.destination?.repo || 'local'} ({eff.destination?.branch || 'patch'})
                          </span>
                          <StatusPill status={eff.status} />
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {(selectedRun.timeline || []).length > 0 && (
                <div className="p-4 border border-ink-border rounded-panel bg-paper space-y-2">
                  <h3 className="text-[13px] font-semibold text-ink">Workflow timeline</h3>
                  <ol className="divide-y divide-ink-border/40 text-[12px]">
                    {selectedRun.timeline!.map((item, idx) => (
                      <li key={idx} className="py-2 flex flex-wrap items-baseline justify-between gap-2">
                        <div>
                          <span className="font-mono text-[11px] text-peacock mr-2">rev {item.revision}</span>
                          <span className="font-semibold text-ink mr-2">{item.event}</span>
                          <span className="text-ink-muted">{item.detail}</span>
                        </div>
                        <span className="font-mono text-[11px] text-ink-faint">{item.at}</span>
                      </li>
                    ))}
                  </ol>
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      <FooterTitleBlock
        scanId={isLocalAgent ? lastScan?.scan_id || '' : tenant.tenantId || 'showcase'}
        region={isLocalAgent ? (lastScan?.regions || []).join(', ') : tenant.region || 'ap-south-1'}
        scannedTime={isLocalAgent ? lastScan?.scanned_at || '' : tenant.connectedAt || ''}
        isOnDevice={true}
      />
    </div>
  );
};

export default WorkflowsPage;
