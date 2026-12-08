import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import {
  Cpu,
  CheckCircle2,
  FileCode2,
  Server,
  Terminal,
  Play,
  RotateCcw,
  ShieldAlert,
  Clock,
  Zap,
  Globe,
  Monitor,
  ArrowRight,
  BarChart3,
  BookOpen,
  Download,
} from 'lucide-react';
import { getArchitecture, runLivePipeline, resetPipeline, getFindings, isLocalBackend } from '../api';
import { useWorkspaceStore } from '../store/workspaceStore';
import { ArchitecturePayload, PipelineExecutionResult } from '../types';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';

export const ArchitecturePage: React.FC = () => {
  const { runtimeTarget, workspaceRevision, tenant, lastScan } = useWorkspaceStore();
  const localMode = isLocalBackend();
  const [arch, setArch] = useState<ArchitecturePayload | null>(null);
  const [selectedScenario, setSelectedScenario] = useState<string>('public');
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [pipelineResult, setPipelineResult] = useState<PipelineExecutionResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        const data = await getArchitecture();
        if (mounted) setArch(data);
      } catch (err) {
        console.warn('Failed to load architecture spec:', err);
      }
    })();
    return () => {
      mounted = false;
    };
  }, [runtimeTarget, workspaceRevision]);

  const handleRunScenario = async () => {
    setIsRunning(true);
    setErrorMsg(null);
    setPipelineResult(null);
    try {
      const res = await runLivePipeline(selectedScenario);
      setPipelineResult(res);
      // Immediately sync findings store with newly synthesized remediation
      await getFindings().catch(() => {});
    } catch (err: any) {
      setErrorMsg(err?.message || 'Pipeline execution failed');
    } finally {
      setIsRunning(false);
    }
  };

  const handleReset = async () => {
    try {
      await resetPipeline();
      await getFindings().catch(() => {});
      setPipelineResult(null);
      setErrorMsg(null);
    } catch (err: any) {
      console.warn('Reset failed:', err);
    }
  };

  const scenarios = [
    {
      key: 'public',
      label: 'S3 Public Access Block Disabled [DPDP Rule 6]',
      severity: 'CRITICAL',
      resource: 'indian-citizen-medical-records-store',
    },
    {
      key: 'encryption',
      label: 'S3 Bucket Missing KMS Encryption [CIS 2.1.1]',
      severity: 'CRITICAL',
      resource: 'production-finance-ledger-2026',
    },
    {
      key: 'admin',
      label: 'IAM Full Admin Wildcard Policy [CIS 1.16]',
      severity: 'HIGH',
      resource: 'developer-temp-admin-policy',
    },
    {
      key: 'logging',
      label: 'S3 Access Logging Inactive [DPDP Rule 7]',
      severity: 'MEDIUM',
      resource: 'customer-pii-audit-storage',
    },
  ];

  return (
    <div className="w-full space-y-8 pb-12">
      {/* 1. Page Header */}
      <section className="space-y-2 max-w-3xl">
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-semibold text-peacock bg-peacock/10 rounded-full">
            <Cpu className="w-3.5 h-3.5" />
            <span>Architecture & Deployment Guide</span>
          </span>
          <span className="text-xs text-ink-muted">AWS ap-south-1 (Mumbai)</span>
        </div>
        <h1 className="font-headline text-3xl sm:text-4xl text-ink tracking-tight font-medium">
          How ARGUS is built and where it runs
        </h1>
        <p className="text-[15px] text-ink-muted leading-relaxed">
          Scanning, planning and fix drafting run in a local agent on a machine you control. The public portal only hosts a
          fictional sample, the research results and the downloads. ARGUS produces technical evidence for DPDP Act 2023
          reviews; it does not certify compliance.
        </p>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Link
            to="/results"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control bg-peacock text-paper text-xs font-semibold hover:bg-peacock-hover transition-colors"
          >
            <BarChart3 className="w-3.5 h-3.5" />
            <span>Research results</span>
          </Link>
          <Link
            to="/docs"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control bg-paper border border-ink-border text-ink text-xs font-semibold hover:bg-mist transition-colors"
          >
            <BookOpen className="w-3.5 h-3.5 text-peacock" />
            <span>DPDP and IAM docs</span>
          </Link>
          <Link
            to="/downloads"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control bg-paper border border-ink-border text-ink text-xs font-semibold hover:bg-mist transition-colors"
          >
            <Download className="w-3.5 h-3.5 text-forest" />
            <span>Downloads</span>
          </Link>
        </div>
      </section>

      {/* 1b. Hybrid Architecture Deployment Split (EC2 Showcase <-> Browser Bridge <-> Local Engine) */}
      <section className="bg-paper border border-ink-border rounded-xl p-6 shadow-sm space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-ink-border/60 pb-3">
          <div>
            <h2 className="font-headline text-xl text-ink font-semibold">
              Where each part runs
            </h2>
            <p className="text-xs text-ink-muted mt-0.5">
              Connected to: <strong className="text-peacock">{localMode ? 'Local agent (127.0.0.1:8742)' : 'Public showcase (fictional sample)'}</strong>
            </p>
          </div>
          <span className="px-2.5 py-1 text-[11px] font-mono bg-forest/10 text-forest border border-forest/25 rounded-full font-semibold">
            No customer data on the portal
          </span>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-11 gap-3 items-stretch">
          <div className="lg:col-span-5 p-4 bg-mist/40 border border-ink-border rounded-xl space-y-2.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-sm text-ink">
                <Globe className="w-4 h-4 text-peacock" />
                <span>1. Public portal</span>
              </div>
              <span className="text-[10px] font-mono bg-paper px-2 py-0.5 rounded border border-ink-border">
                13.201.224.53
              </span>
            </div>
            <p className="text-[11.5px] text-ink-muted">
              One EC2 <code className="font-mono">t3.micro</code> in <code className="font-mono">ap-south-1</code> serves the dashboard with a fictional sample workspace (SwasthyaPay), a sample pipeline run, research results, documentation and downloads.
            </p>
            <ul className="text-[11px] text-ink space-y-1">
              <li>• Stores no customer AWS credentials or personal data</li>
              <li>• Refuses <code className="font-mono">/api/scan/*</code> (403): scans only run in the local agent</li>
            </ul>
          </div>

          <div className="lg:col-span-1 flex items-center justify-center py-1">
            <div className="flex lg:flex-col items-center gap-1 text-[10px] font-mono text-peacock font-semibold">
              <ArrowRight className="w-4 h-4 hidden lg:block" />
              <span>Bridge</span>
              <span className="text-ink-faint">Loopback</span>
            </div>
          </div>

          <div className="lg:col-span-5 p-4 bg-forest/5 border border-forest/30 rounded-xl space-y-2.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-sm text-ink">
                <Monitor className="w-4 h-4 text-forest" />
                <span>2. Local agent</span>
              </div>
              <span className="text-[10px] font-mono bg-paper text-forest px-2 py-0.5 rounded border border-forest/30">
                127.0.0.1:8742
              </span>
            </div>
            <p className="text-[11.5px] text-ink-muted">
              Runs on a workstation you control: Terraform and read-only AWS scanners (identity checked by <code className="font-mono">iam_guard</code>), attack graph and MILP planner, privacy airlock, optional Ollama <code className="font-mono">argus-m1-sft</code>, bundled <code className="font-mono">opa.exe</code> and the patch exporter.
            </p>
            <ul className="text-[11px] text-ink space-y-1">
              <li>• State kept in local SQLite (<code className="font-mono">argus_state.db</code>, <code className="font-mono">vault.db</code>)</li>
              <li>• Nothing is applied automatically: every fix needs your approval and a re-scan</li>
            </ul>
          </div>
        </div>
      </section>

      {/* 2. The fictional sample workspace */}
      <section className="bg-paper border border-ink-border rounded-xl p-6 shadow-sm space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-ink-border/60 pb-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="font-semibold text-ink text-base">The sample workspace: SwasthyaPay</span>
              <span className="px-2 py-0.5 text-[11px] font-mono bg-mist text-ink-muted rounded">
                Fictional company
              </span>
            </div>
            <p className="text-xs text-ink-muted mt-0.5">
              An invented health-payments startup used to populate the showcase. None of its data is real.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-semibold bg-terracotta/10 text-terracotta rounded">
              <ShieldAlert className="w-3.5 h-3.5" />
              <span>Sample data only</span>
            </span>
          </div>
        </div>

        {/* Before vs After Grid */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {/* Before */}
          <div className="p-4 bg-terracotta/5 border border-terracotta/20 rounded-lg space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-terracotta uppercase tracking-wider">What the sample contains</span>
              <span className="text-xs font-mono text-terracotta bg-terracotta/10 px-2 py-0.5 rounded">Misconfigured</span>
            </div>
            <ul className="text-xs space-y-2 text-ink">
              <li className="flex items-start gap-2">
                <span className="text-terracotta font-bold">•</span>
                <span><strong>Common misconfigurations:</strong> public or unencrypted S3 buckets, missing access logging, open security groups and a wildcard IAM policy.</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-terracotta font-bold">•</span>
                <span><strong>Attack paths:</strong> routes from internet-facing entry points and access keys to buckets tagged as holding personal data.</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-terracotta font-bold">•</span>
                <span><strong>DPDP technical checks:</strong> encryption, public access, logging, retention and region rules, mapped to the DPDP Rules.</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-terracotta font-bold">•</span>
                <span><strong>Why local:</strong> teams handling personal data often cannot send infrastructure details to a hosted AI service.</span>
              </li>
            </ul>
          </div>

          {/* After */}
          <div className="p-4 bg-forest/5 border border-forest/20 rounded-lg space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-forest uppercase tracking-wider">What ARGUS produces</span>
              <span className="text-xs font-mono text-forest bg-forest/10 px-2 py-0.5 rounded">For your review</span>
            </div>
            <ul className="text-xs space-y-2 text-ink">
              <li className="flex items-start gap-2">
                <span className="text-forest font-bold">•</span>
                <span><strong>Fix drafts:</strong> Terraform changes drafted by templates or the local model and checked by the OPA gate. You approve each one; a re-scan confirms the fix.</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-forest font-bold">•</span>
                <span><strong>A fix plan:</strong> up to K changes chosen to cut the most modeled exposure from entry points to sensitive resources.</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-forest font-bold">•</span>
                <span><strong>Privacy receipts:</strong> a record of which attributes were projected and masked before any fix was drafted.</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-forest font-bold">•</span>
                <span><strong>Compliance evidence:</strong> technical check results mapped to DPDP Rules, for your auditor. Not a certification.</span>
              </li>
            </ul>
          </div>
        </div>
      </section>

      {/* 3. The 6-Stage End-to-End Pipeline */}
      <section className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="font-headline text-xl text-ink font-semibold">
            The pipeline
          </h2>
          <span className="text-xs text-ink-muted">6 stages</span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
          {arch?.pipeline_layers?.map((layer) => (
            <div
              key={layer.layer}
              className="p-4 bg-paper border border-ink-border rounded-xl shadow-xs space-y-2 flex flex-col justify-between"
            >
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="w-6 h-6 rounded-full bg-peacock/10 text-peacock font-mono text-xs font-bold flex items-center justify-center">
                    {layer.layer}
                  </span>
                  <span className="text-[11px] text-ink-muted font-mono uppercase tracking-wider">
                    Stage {layer.layer}
                  </span>
                </div>
                <h3 className="text-sm font-semibold text-ink">{layer.name}</h3>
                <p className="text-xs text-ink-muted mt-1 leading-relaxed">{layer.purpose}</p>
              </div>

              <div className="pt-2 border-t border-ink-border/50">
                <div className="flex flex-wrap gap-1">
                  {layer.components.map((comp, i) => (
                    <span
                      key={i}
                      className="inline-block px-1.5 py-0.5 text-[10px] font-mono bg-mist text-ink-muted rounded"
                    >
                      {comp}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* 4. Sample pipeline run (showcase only: the local agent refuses sample scenarios) */}
      {localMode ? (
        <section className="bg-paper border border-ink-border rounded-xl p-6 shadow-sm space-y-2">
          <div className="flex items-center gap-2">
            <Terminal className="w-5 h-5 text-peacock" />
            <h2 className="font-headline text-xl text-ink font-semibold">Sample pipeline run</h2>
          </div>
          <p className="text-xs text-ink-muted">
            Sample scenarios run only on the public showcase, so they never mix fictional findings into your workspace. To
            see the pipeline on your own infrastructure, run a scan from <Link to="/setup" className="text-peacock hover:underline">Setup</Link>.
          </p>
        </section>
      ) : (
      <section className="bg-paper border border-ink-border rounded-xl p-6 shadow-sm space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-ink-border/60 pb-4">
          <div>
            <div className="flex items-center gap-2">
              <Terminal className="w-5 h-5 text-peacock" />
              <h2 className="font-headline text-xl text-ink font-semibold">
                Sample pipeline run
              </h2>
            </div>
            <p className="text-xs text-ink-muted mt-1">
              Runs one fictional scenario through the pipeline on the showcase server. Each stage reports whether its component
              actually ran there.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={handleReset}
              className="px-3 py-1.5 text-xs text-ink-muted hover:text-ink border border-ink-border rounded-control hover:bg-mist transition-colors flex items-center gap-1.5"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>Reset sample</span>
            </button>
            <button
              onClick={handleRunScenario}
              disabled={isRunning}
              className="px-4 py-1.5 text-xs font-medium bg-peacock text-paper rounded-control hover:bg-peacock-hover active:bg-peacock-dark transition-colors shadow-sm flex items-center gap-1.5 disabled:opacity-50"
            >
              {isRunning ? (
                <>
                  <Zap className="w-3.5 h-3.5 animate-spin" />
                  <span>Running…</span>
                </>
              ) : (
                <>
                  <Play className="w-3.5 h-3.5 fill-current" />
                  <span>Run sample</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Scenario Selection Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
          {scenarios.map((sc) => {
            const isSelected = selectedScenario === sc.key;
            return (
              <button
                key={sc.key}
                type="button"
                onClick={() => setSelectedScenario(sc.key)}
                className={`p-3 text-left rounded-lg border transition-all ${
                  isSelected
                    ? 'border-peacock bg-peacock/5 ring-1 ring-peacock'
                    : 'border-ink-border/80 bg-mist/30 hover:bg-mist/60'
                }`}
              >
                <div className="flex items-center justify-between mb-1">
                  <span
                    className={`text-[10px] font-mono px-1.5 py-0.5 rounded ${
                      sc.severity === 'CRITICAL'
                        ? 'bg-terracotta/10 text-terracotta font-bold'
                        : 'bg-saffron/10 text-saffron font-bold'
                    }`}
                  >
                    {sc.severity}
                  </span>
                  {isSelected && <span className="text-xs text-peacock font-semibold">Active</span>}
                </div>
                <p className="text-xs font-semibold text-ink leading-tight line-clamp-2">{sc.label}</p>
                <p className="text-[11px] font-mono text-ink-muted truncate mt-1">{sc.resource}</p>
              </button>
            );
          })}
        </div>

        {/* Live Execution Output Area */}
        {errorMsg && (
          <div className="p-3 bg-terracotta/10 border border-terracotta/30 text-terracotta text-xs rounded-lg">
            Error: {errorMsg}
          </div>
        )}

        {isRunning && (
          <div className="p-8 text-center space-y-3 bg-mist/30 border border-dashed border-ink-border rounded-xl">
            <Zap className="w-8 h-8 text-peacock animate-bounce mx-auto" />
            <p className="text-sm font-semibold text-ink">Running the sample through the pipeline…</p>
            <p className="text-xs text-ink-muted font-mono">
              [1] Load &rarr; [2] Airlock &rarr; [3] Attack path &rarr; [4] Fix drafting &rarr; [5] OPA gate &rarr; [6] Diff
            </p>
          </div>
        )}

        {pipelineResult && (
          <div className="space-y-4 animate-fade-in pt-2">
            {/* Telemetry Summary Bar */}
            <div className="p-3 bg-forest/10 border border-forest/30 rounded-lg flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-forest" />
                <span className="text-xs font-semibold text-ink">
                  Sample run finished: {pipelineResult.title}
                </span>
              </div>
              <div className="flex items-center gap-3 text-xs font-mono">
                <span className="text-ink-muted flex items-center gap-1">
                  <Clock className="w-3.5 h-3.5" />
                  <span>Total time: <strong>{pipelineResult.total_latency_ms} ms</strong></span>
                </span>
                <span className="text-forest bg-forest/20 px-2 py-0.5 rounded font-bold">
                  Gate: {(pipelineResult as any).gate_status === 'NOT_RUN' ? 'not run' : ((pipelineResult as any).gate_status || 'unknown').toLowerCase()}
                </span>
              </div>
            </div>

            {/* Stages Grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 text-xs">
              {pipelineResult.stages.map((st) => (
                <div key={st.stage} className="p-2.5 bg-mist/50 border border-ink-border/70 rounded-lg space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-ink">Stage {st.stage}: {st.name}</span>
                    <span className="font-mono text-[10px] text-ink-muted">{st.latency_ms} ms</span>
                  </div>
                  <p className="text-ink-muted text-[11px] leading-tight">{st.details}</p>
                </div>
              ))}
            </div>

            {/* Code Output Split View */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {/* Patch-IR (JSON) */}
              <div className="p-4 bg-paper border border-ink-border rounded-lg space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-ink flex items-center gap-1.5">
                    <FileCode2 className="w-3.5 h-3.5 text-peacock" />
                    <span>Drafted Patch-IR</span>
                  </span>
                  <span className="text-[10px] font-mono text-peacock bg-peacock/10 px-2 py-0.5 rounded">
                    {(pipelineResult as any).generator === 'argus-m1-sft' ? 'Local model' : 'Template'}
                  </span>
                </div>
                <pre className="p-3 bg-mist/70 border border-ink-border/60 rounded text-[11px] font-mono text-ink overflow-x-auto max-h-48 leading-relaxed">
                  {JSON.stringify(pipelineResult.patch_ir, null, 2)}
                </pre>
              </div>

              {/* Remediated Terraform Diff */}
              <div className="p-4 bg-paper border border-ink-border rounded-lg space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-ink flex items-center gap-1.5">
                    <FileCode2 className="w-3.5 h-3.5 text-forest" />
                    <span>Terraform change (illustrative)</span>
                  </span>
                  <span className="text-[10px] font-mono text-forest bg-forest/10 px-2 py-0.5 rounded">
                    Not applied
                  </span>
                </div>
                <pre className="p-3 bg-mist/70 border border-ink-border/60 rounded text-[11px] font-mono text-ink overflow-x-auto max-h-48 leading-relaxed">
                  {pipelineResult.diff.after}
                </pre>
              </div>
            </div>
          </div>
        )}
      </section>
      )}

      {/* 5. Deployment options */}
      <section className="bg-paper border border-ink-border rounded-xl p-6 shadow-sm space-y-4">
        <div className="flex items-center justify-between border-b border-ink-border/60 pb-3">
          <div className="flex items-center gap-2">
            <Server className="w-5 h-5 text-peacock" />
            <h2 className="font-headline text-xl text-ink font-semibold">
              Deployment options
            </h2>
          </div>
          <span className="text-xs text-ink-muted">Available today and planned</span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {arch?.deployment_options?.map((dep, idx) => (
            <div key={idx} className="p-4 bg-mist/40 border border-ink-border rounded-lg space-y-2">
              <span className="text-xs font-mono font-bold text-peacock bg-peacock/10 px-2 py-0.5 rounded inline-block">
                {dep.cost}
              </span>
              <h3 className="text-sm font-semibold text-ink">{dep.type}</h3>
              <p className="text-xs text-ink-muted leading-relaxed">{dep.description}</p>
            </div>
          ))}
        </div>

        <div className="p-4 bg-mist/60 border border-ink-border rounded-lg text-xs text-ink space-y-2">
          <p className="font-semibold text-ink">Ways to use ARGUS:</p>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
            <div className="p-2.5 bg-paper rounded border border-ink-border/60">
              <span className="font-mono font-bold text-peacock block mb-1">1. Desktop agent (available)</span>
              <p className="text-ink-muted">
                Install the agent, open the dashboard it serves and scan a Terraform folder, a Git repository or an AWS account
                with a read-only role.
              </p>
            </div>
            <div className="p-2.5 bg-paper rounded border border-ink-border/60">
              <span className="font-mono font-bold text-peacock block mb-1">2. Pull-request check (planned)</span>
              <p className="text-ink-muted">
                Not available yet. The plan is a CI step that scans each pull request and comments with findings and suggested
                patches. It would not commit fixes on its own.
              </p>
            </div>
            <div className="p-2.5 bg-paper rounded border border-ink-border/60">
              <span className="font-mono font-bold text-peacock block mb-1">3. Dashboard (available)</span>
              <p className="text-ink-muted">
                Review findings, attack paths and the fix plan, approve or export patches, and download compliance evidence for
                your auditor.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Footer System Block */}
      <FooterTitleBlock
        scanId={localMode ? lastScan?.scan_id || 'no scan yet' : tenant.tenantId || 'sample'}
        region={localMode ? (lastScan?.regions || []).join(', ') : tenant.region || 'ap-south-1'}
        scannedTime={localMode ? lastScan?.scanned_at || '' : tenant.connectedAt || ''}
        isOnDevice={localMode}
      />
    </div>
  );
};
