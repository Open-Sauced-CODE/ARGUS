import React, { useMemo } from 'react';
import { useSearchParams, useNavigate, Link } from 'react-router-dom';
import { getCompliance, getInitialCompliance, isLocalBackend, isFindingResolved, findingStateLabel } from '../api';
import { useLiveData } from '../hooks/useLiveData';
import { LocalDataNotice } from '../components/common/LocalDataNotice';
import { iamComp, iamFindings } from '../types';
import { useFindingsStore } from '../store/findingsStore';
import { useWorkspaceStore } from '../store/workspaceStore';
import { RadialProgressRing } from '../components/compliance/RadialProgressRing';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';
import { ArrowRight, CheckCircle2, AlertTriangle } from 'lucide-react';

export const CompliancePage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();

  const findings = useFindingsStore((s) => s.findings);
  const { runtimeTarget, workspaceRevision, tenant, lastScan } = useWorkspaceStore();

  // Scores come from the engine: the share of checked resources with no open finding. Approving a
  // finding, exporting a patch or opening a PR does not change them; a covered re-scan does.
  const live = useLiveData<iamComp[]>(() => getCompliance(), [findings, runtimeTarget, workspaceRevision], () =>
    getInitialCompliance()
  );
  const rules = live.data;
  const loading = live.loading && !live.loaded;

  // Filter rules into scored (rings) and visibility (region statement)
  const scoredRules = useMemo(() => {
    return rules.filter((r) => !r.is_visibility_flag && (r.compliance_pct !== undefined || r.score_pct !== undefined));
  }, [rules]);

  const regionRule = useMemo(() => {
    return rules.find((r) => r.is_visibility_flag || r.rule_id === 'dpdp.rule15_residency');
  }, [rules]);

  // Mean of the scored rules (null when nothing has been scored yet)
  const overallReadinessPct = useMemo<number | null>(() => {
    if (scoredRules.length === 0) return null;
    const total = scoredRules.reduce((acc, r) => acc + (r.compliance_pct ?? r.score_pct ?? 0), 0);
    return Math.round(total / scoredRules.length);
  }, [scoredRules]);

  // Open findings: everything the latest scan still reports, whatever its review state.
  const openFindings = useMemo(() => findings.filter((f) => !isFindingResolved(f)), [findings]);
  const totalFailingCount = openFindings.length;
  const approvedOpenCount = openFindings.filter(
    (f) => f.auto_apply_status === 'APPROVED' || f.auto_apply_status === 'APPLIED' || f.remediation_status === 'PATCH_EXPORTED' || f.remediation_status === 'PR_OPENED' || f.remediation_status === 'BRANCH_CREATED'
  ).length;
  const notRecheckedCount = openFindings.filter((f) => f.coverage_state === 'not_rechecked').length;

  // Lowest-percentage rule as default
  const defaultRuleId = useMemo(() => {
    if (scoredRules.length === 0) return 'dpdp.rule6_public_exposure';
    const sorted = [...scoredRules].sort(
      (a, b) => (a.compliance_pct ?? a.score_pct ?? 100) - (b.compliance_pct ?? b.score_pct ?? 100)
    );
    return sorted[0].rule_id;
  }, [scoredRules]);

  const urlRuleId = searchParams.get('rule');
  const activeRuleId = urlRuleId || defaultRuleId;

  const handleSelectRule = (ruleId: string) => {
    setSearchParams({ rule: ruleId }, { replace: true });
  };

  // Currently selected rule
  const selectedRule = useMemo(() => {
    return rules.find((r) => r.rule_id === activeRuleId) || scoredRules[0] || rules[0];
  }, [rules, scoredRules, activeRuleId]);

  // Findings belonging to the selected rule
  const ruleFindings = useMemo(() => {
    if (!selectedRule) return [];
    return findings.filter((f) => {
      if (selectedRule.finding_ids && selectedRule.finding_ids.length > 0) {
        return selectedRule.finding_ids.includes(f.finding_id);
      }
      return f.rule_id === selectedRule.rule_id;
    });
  }, [findings, selectedRule]);

  // One state label everywhere (server lifecycle): "Approved, awaiting verification" etc.
  const getStatusLabel = (f: iamFindings) => findingStateLabel(f);

  const getSeverityLabel = (sev: string) => {
    return sev.charAt(0).toUpperCase() + sev.slice(1).toLowerCase();
  };

  return (
    <div className="w-full space-y-6">
      {/* 1. Header Section */}
      <section className="space-y-1.5 max-w-2xl">
        <h1 className="font-headline text-3xl sm:text-4xl text-ink tracking-tight font-medium">
          {overallReadinessPct == null
            ? isLocalBackend() && !live.loaded
              ? 'Loading DPDP evidence…'
              : 'No DPDP evidence yet.'
            : `${overallReadinessPct}% of checked resources pass the DPDP technical controls.`}
        </h1>
        <p className="text-[15px] text-ink-muted">
          {totalFailingCount} open {totalFailingCount === 1 ? 'finding' : 'findings'}
          {approvedOpenCount > 0 ? ` (${approvedOpenCount} approved or exported, awaiting verification)` : ''}
          {notRecheckedCount > 0 ? `, ${notRecheckedCount} not rechecked by the last re-scan` : ''}. Scores change only
          when a re-scan confirms a fix.
        </p>
        <p className="text-[12px] text-ink-faint">
          Technical evidence for DPDP Rules 6, 7, 8 and 15 from the scanned configuration. It is not a legal assessment
          or a certification of compliance.
        </p>
      </section>

      {/* 2. Local-engine state (loading / no scan yet / failed refresh with results kept and labelled) */}
      <LocalDataNotice
        loading={live.loading}
        loaded={live.loaded}
        error={live.error}
        onRetry={live.reload}
        subject="DPDP evidence"
      />
      {loading ? (
        <div className="space-y-4 animate-pulse">
          <div className="h-32 bg-ink-border/30 rounded-panel" />
          <div className="h-64 bg-ink-border/30 rounded-panel" />
        </div>
      ) : (
        <>
          {/* 3. Radial Progress Rings Row (open on mist canvas, separated by hairlines, no boxes) */}
          <section
            aria-label="Compliance Rules Overview"
            className="grid grid-cols-2 md:grid-cols-5 divide-y md:divide-y-0 md:divide-x divide-ink-border border-y border-ink-border py-4"
          >
            {scoredRules.map((r) => {
              const pct = r.compliance_pct ?? r.score_pct ?? 0;
              const failing = r.failing_count ?? r.violations_count ?? 0;
              return (
                <div key={r.rule_id} className="flex justify-center p-2" title={r.score_basis || undefined}>
                  <RadialProgressRing
                    ruleId={r.rule_id}
                    name={r.name}
                    percentage={pct}
                    failingCount={failing}
                    isSelected={activeRuleId === r.rule_id}
                    onSelect={handleSelectRule}
                  />
                </div>
              );
            })}

            {/* Rule 15 Region Statement (no ring, plain statement from data) */}
            {regionRule && (
              <div className="col-span-2 md:col-span-1 flex flex-col justify-center items-center md:items-start text-center md:text-left p-4 space-y-1.5">
                <p className="text-[12px] uppercase font-mono text-ink-faint">
                  {regionRule.name || 'Rule 15 Region'}
                </p>
                {regionRule.residency?.cross_border_resources && regionRule.residency.cross_border_resources.length > 0 ? (
                  <div className="flex items-center gap-1.5 text-saffron font-medium text-[13.5px]">
                    <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                    <span>{regionRule.residency.cross_border_resources.length} resources outside {regionRule.residency.home_region}</span>
                  </div>
                ) : (
                  <div className="flex items-center gap-1.5 text-verdigris font-medium text-[13.5px]">
                    <CheckCircle2 className="w-4 h-4 flex-shrink-0" />
                    <span>All scanned resources are in {regionRule.residency?.home_region || 'the home region'}</span>
                  </div>
                )}
                <p className="text-[12px] text-ink-muted">
                  Where personal-data stores are configured to live. Data transfers themselves are not observed.
                </p>
              </div>
            )}
          </section>

          {/* 4. Findings Ruled List under Selected Rule */}
          <section className="space-y-4 pt-1" aria-label="Rule Findings Details">
            <div className="flex items-center justify-between pb-2 border-b border-ink-border">
              <div>
                <h2 className="font-headline text-2xl text-ink font-medium">
                  Findings under {selectedRule?.name || 'selected rule'}
                </h2>
                <p className="text-[12.5px] text-ink-muted pt-0.5">
                  {selectedRule?.description || 'Rule requirements and verified configurations.'}
                </p>
              </div>

              <Link
                to="/approvals"
                className="inline-flex items-center gap-1 text-[13px] font-medium text-peacock hover:underline"
              >
                <span>Open the approval queue</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </Link>
            </div>

            {ruleFindings.length === 0 ? (
              <div className="py-8 text-center text-ink-muted text-[13.5px]">
                No open findings under this rule.
              </div>
            ) : (
              <div className="divide-y divide-ink-border/50">
                {/* Column Headers */}
                <div className="flex items-center justify-between text-[12px] text-ink-faint py-2">
                  <span className="flex-1">Finding</span>
                  <span className="w-32 hidden sm:block text-left">Resource</span>
                  <span className="w-24 text-left">Severity</span>
                  <span className="w-32 text-right">Status</span>
                </div>

                {/* Rows */}
                {ruleFindings.map((finding) => (
                  <div
                    key={finding.finding_id}
                    onClick={() => navigate(`/approvals?finding=${finding.finding_id}`)}
                    className="py-3 flex items-center justify-between gap-4 group cursor-pointer hover:bg-ink-border/30 -mx-2 px-2 rounded-control transition-colors"
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        navigate(`/approvals?finding=${finding.finding_id}`);
                      }
                    }}
                  >
                    {/* Title */}
                    <div className="flex-1 min-w-0 pr-2">
                      <p className="text-[14px] font-medium text-ink group-hover:text-peacock transition-colors truncate">
                        {finding.title}
                      </p>
                      <p className="text-[11.5px] text-ink-muted truncate sm:hidden font-mono mt-0.5">
                        {finding.resource_id}
                      </p>
                    </div>

                    {/* Resource ID in Mono */}
                    <div className="w-32 hidden sm:block font-mono text-[12px] text-ink-muted truncate">
                      {finding.resource_id}
                    </div>

                    {/* Severity plain text */}
                    <div className="w-24 text-[13px] text-ink">
                      {getSeverityLabel(finding.severity)}
                    </div>

                    {/* Status plain text */}
                    <div className="w-32 text-right text-[13px] text-ink-muted font-sans capitalize">
                      {getStatusLabel(finding)}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}

      {/* 5. Footer Title Block */}
      <FooterTitleBlock
        scanId={isLocalBackend() ? lastScan?.scan_id || '' : tenant.tenantId || 'sample'}
        region={isLocalBackend() ? (lastScan?.regions || []).join(', ') : tenant.region || 'ap-south-1'}
        scannedTime={isLocalBackend() ? lastScan?.scanned_at || '' : tenant.connectedAt || ''}
        isOnDevice={true}
      />
    </div>
  );
};

export default CompliancePage;
