import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Cloud,
  Copy,
  Download,
  ExternalLink,
  Info,
  Key,
  RefreshCw,
  Sparkles,
  XCircle,
} from 'lucide-react';
import {
  copyText,
  getDoctorApi,
  getLocalStatus,
  getReleases,
  getScannerRoleApi,
  getScansApi,
  startOllamaApi,
  timeAgo,
} from '../api';
import {
  DoctorAction,
  DoctorCheck,
  DoctorState,
  LocalStatusPayload,
  ReleasesPayload,
  ScanHistoryRow,
  ScannerRolePayload,
} from '../types';
import { useWorkspaceStore, switchToLocalEngine } from '../store/workspaceStore';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';
import rawReleases from '../mock/mockReleases.json';

const STATE_STYLES: Record<DoctorState, { icon: React.ReactNode; badge: string; text: string }> = {
  ok: {
    icon: <CheckCircle2 className="w-4 h-4 text-forest flex-shrink-0" />,
    badge: 'bg-forest/15 text-forest',
    text: 'OK',
  },
  warn: {
    icon: <AlertTriangle className="w-4 h-4 text-saffron-dark flex-shrink-0" />,
    badge: 'bg-saffron/20 text-saffron-dark',
    text: 'CHECK',
  },
  error: {
    icon: <XCircle className="w-4 h-4 text-garnet flex-shrink-0" />,
    badge: 'bg-garnet/10 text-garnet',
    text: 'ACTION NEEDED',
  },
  info: {
    icon: <Info className="w-4 h-4 text-lapis flex-shrink-0" />,
    badge: 'bg-lapis/10 text-lapis',
    text: 'INFO',
  },
};

/** Client-side checks from /api/local/status, used only when the engine has no /api/local/doctor. */
function basicChecksFromStatus(st: LocalStatusPayload | null): DoctorCheck[] {
  if (!st) return [];
  const ollama = st.ollama || ({} as LocalStatusPayload['ollama']);
  const modelReady = Boolean(ollama.argus_sft_ready || ollama.argus_rft_ready || ollama.base_model_ready);
  const recent = st.recent_scans?.[0];
  return [
    {
      id: 'engine',
      label: 'Local engine and session token',
      state: 'ok',
      detail: 'This dashboard is served by the ARGUS local agent with a per-launch session token.',
      action: null,
    },
    {
      id: 'opa',
      label: 'OPA verification gate (opa.exe)',
      state: st.opa_ready ? 'ok' : 'error',
      detail: st.opa_ready ? st.opa_path || 'Bundled OPA found.' : 'OPA binary not found: the verification gate is skipped.',
      action: null,
    },
    {
      id: 'ollama',
      label: 'Ollama and argus-m1 model',
      state: ollama.running && modelReady ? 'ok' : 'warn',
      detail: ollama.running
        ? modelReady
          ? ollama.argus_sft_ready || ollama.argus_rft_ready
            ? `Ollama ${ollama.version || ''} running with argus-m1.`
            : `Ollama ${ollama.version || ''} running with base model ${ollama.base_model} (not fine-tuned).`
          : 'Ollama is running but argus-m1 is not registered. Tier 0 templates still work.'
        : 'Ollama is not running. Tier 0 templates still work; Tier 1 needs Ollama.',
      action: !ollama.running && ollama.ollama_installed
        ? { kind: 'start_ollama', label: 'Start Ollama' }
        : !modelReady
        ? { kind: 'setup_model', label: 'Set up model' }
        : null,
    },
    {
      id: 'm2',
      label: 'M2 autonomy gate',
      state: 'info',
      detail: st.m2_status?.message || st.m2_status?.status || 'Human review only.',
      action: null,
    },
    {
      id: 'source',
      label: 'Source connected',
      state: recent ? 'ok' : 'warn',
      detail: recent
        ? `Last scan: ${recent.source_type} ${recent.target} (${timeAgo(recent.scanned_at)}).`
        : 'No scan yet: the workspace shows sample data.',
      action: { kind: 'scan', label: recent ? 'Scan again' : 'Start a scan' },
    },
  ];
}

export const SetupPage: React.FC = () => {
  const navigate = useNavigate();
  const {
    runtimeTarget,
    serverHealth,
    workspaceRevision,
    localStatus,
    localEngineDetected,
    openOnboardingModal,
    setLocalEngineDetected,
    tenant,
  } = useWorkspaceStore();
  const isLocalAgent = runtimeTarget === 'local' && serverHealth?.runtime_mode === 'local_agent';

  const [checks, setChecks] = useState<DoctorCheck[]>([]);
  const [generatedAt, setGeneratedAt] = useState<string | null>(null);
  const [doctorFallback, setDoctorFallback] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [copied, setCopied] = useState<string | null>(null);

  const [role, setRole] = useState<ScannerRolePayload | null>(null);
  const [roleError, setRoleError] = useState<string | null>(null);
  const [scans, setScans] = useState<ScanHistoryRow[]>([]);
  const [activeScans, setActiveScans] = useState<string[]>([]);
  const [scansError, setScansError] = useState<string | null>(null);

  const [releases, setReleases] = useState<ReleasesPayload>(() => JSON.parse(JSON.stringify(rawReleases)));

  const loadDoctor = async () => {
    setLoading(true);
    try {
      const doc = await getDoctorApi();
      setChecks(doc.checks);
      setGeneratedAt(doc.generated_at);
      setDoctorFallback(null);
    } catch (err: any) {
      setChecks(basicChecksFromStatus(useWorkspaceStore.getState().localStatus));
      setGeneratedAt(null);
      setDoctorFallback(err?.message || 'Full checklist unavailable on this engine.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!isLocalAgent) {
      getReleases()
        .then((r) => {
          if (r?.current_release) setReleases(r);
        })
        .catch(() => {});
      return;
    }
    loadDoctor();
    getScannerRoleApi()
      .then((r) => {
        setRole(r);
        setRoleError(null);
      })
      .catch((err: any) => setRoleError(err?.message || 'Scanner role helper unavailable.'));
    getScansApi()
      .then((r) => {
        setScans(r.scans);
        setActiveScans(r.active);
        setScansError(null);
      })
      .catch((err: any) => setScansError(err?.message || 'Scan history unavailable.'));
  }, [isLocalAgent, workspaceRevision]);

  // If the doctor endpoint is missing, keep the basic checks in sync with the latest status.
  useEffect(() => {
    if (doctorFallback) setChecks(basicChecksFromStatus(localStatus));
  }, [localStatus, doctorFallback]);

  const flashCopied = (key: string) => {
    setCopied(key);
    setTimeout(() => setCopied((k) => (k === key ? null : k)), 2000);
  };

  const runAction = async (check: DoctorCheck, action: DoctorAction) => {
    setActionMsg(null);
    switch (action.kind) {
      case 'start_ollama': {
        setActionBusy(check.id);
        try {
          await startOllamaApi();
          setActionMsg({ ok: true, text: 'Ollama started and reachable on 127.0.0.1:11434.' });
          const st = await getLocalStatus().catch(() => null);
          if (st) setLocalEngineDetected(true, st);
          await loadDoctor();
        } catch (err: any) {
          setActionMsg({ ok: false, text: err?.message || 'Could not start Ollama. Launch Ollama for Windows first.' });
        } finally {
          setActionBusy(null);
        }
        return;
      }
      case 'setup_model':
        openOnboardingModal();
        return;
      case 'scan':
        openOnboardingModal();
        return;
      case 'open_url': {
        const url = action.value || '';
        if (url.startsWith('/')) {
          const [path, hash] = url.split('#');
          if (path && path !== window.location.pathname) navigate(path);
          if (hash) {
            setTimeout(() => document.getElementById(hash)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
          }
        } else if (url) {
          window.open(url, '_blank', 'noopener,noreferrer');
        }
        return;
      }
      case 'copy':
        if (action.value && (await copyText(action.value))) flashCopied(`action:${check.id}`);
        return;
      default:
        if (action.value) {
          if (await copyText(action.value)) flashCopied(`action:${check.id}`);
        }
    }
  };

  const counts = useMemo(() => {
    const c = { ok: 0, warn: 0, error: 0, info: 0 } as Record<DoctorState, number>;
    checks.forEach((ch) => {
      c[ch.state] = (c[ch.state] || 0) + 1;
    });
    return c;
  }, [checks]);

  // ---------------------------------------------------------------------------
  // Public portal: no local engine here, so show how to get one.
  // ---------------------------------------------------------------------------
  if (!isLocalAgent) {
    const artifacts = releases.current_release?.artifacts || [];
    return (
      <div className="w-full space-y-6">
        <section className="space-y-1.5 max-w-2xl">
          <h1 className="font-headline text-3xl sm:text-4xl text-ink tracking-tight font-medium">
            Get ARGUS on your machine.
          </h1>
          <p className="text-[15px] text-ink-muted">
            This public showcase only holds sample data. Scanning, the attack graph, the airlock and the local model run in the
            ARGUS local engine on your own computer (<code className="font-mono text-xs bg-paper px-1.5 py-0.5 rounded border border-ink-border">127.0.0.1:8742</code>).
          </p>
        </section>

        {localEngineDetected && (
          <div className="p-4 bg-forest/10 border border-forest/30 rounded-xl flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2 text-forest font-bold">
              <CheckCircle2 className="w-4 h-4" />
              <span>An ARGUS local engine is running on this computer.</span>
            </div>
            <button
              type="button"
              onClick={switchToLocalEngine}
              className="px-4 py-2 text-xs font-semibold bg-forest text-paper rounded-control hover:bg-forest/90 transition-colors flex-shrink-0"
            >
              Open the local engine
            </button>
          </div>
        )}

        <section className="bg-paper border border-ink-border rounded-2xl p-6 shadow-sm space-y-4">
          <div className="flex items-center gap-2 font-semibold text-peacock text-sm">
            <Sparkles className="w-4 h-4" />
            <span>Install in three steps</span>
          </div>
          <ol className="space-y-2 text-[13px] text-ink-muted list-decimal pl-5 leading-relaxed">
            <li>
              <strong className="text-ink">Download and run the installer</strong> for {releases.latest_version} (per-user install, no admin
              prompt). The tray icon opens <code className="font-mono">http://127.0.0.1:8742</code>.
            </li>
            <li>
              <strong className="text-ink">Open Setup &amp; Health</strong> in the local engine: it checks OPA, Ollama and the argus-m1
              model, and starts Ollama for you.
            </li>
            <li>
              <strong className="text-ink">Scan</strong> a Terraform folder, a <code className="font-mono">plan.json</code>, a GitHub
              repository, or a read-only AWS account (iam_guard checked) with <strong className="text-ink">Scan Repo / AWS</strong>.
            </li>
          </ol>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {artifacts.map((art) => {
              const href = art.download_url || art.portal_download_url || art.github_release_url || null;
              return (
                <div key={art.id} className="p-4 bg-mist/40 border border-ink-border rounded-xl space-y-2 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-bold text-ink">{art.name}</span>
                    <span className="px-2 py-0.5 text-[10px] font-mono font-semibold rounded bg-paper border border-ink-border text-ink-muted">
                      {art.size_display || art.estimated_size}
                    </span>
                  </div>
                  <p className="text-ink-muted">
                    {art.platform} • {art.packaging}
                  </p>
                  {href && art.download_ready ? (
                    <a
                      href={href}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-peacock text-paper rounded-control font-semibold hover:bg-peacock-hover"
                    >
                      <Download className="w-3.5 h-3.5" />
                      <span>Download</span>
                    </a>
                  ) : (
                    <span className="text-[11px] text-saffron-dark">{art.status}</span>
                  )}
                </div>
              );
            })}
          </div>
          <button
            type="button"
            onClick={() => navigate('/downloads')}
            className="inline-flex items-center gap-1 text-[13px] font-medium text-peacock hover:underline"
          >
            <span>All versions, checksums and model packs</span>
            <ExternalLink className="w-3.5 h-3.5" />
          </button>
        </section>
      </div>
    );
  }

  return (
    <div className="w-full space-y-6">
      {/* Header */}
      <section className="space-y-1.5 max-w-2xl">
        <h1 className="font-headline text-3xl sm:text-4xl text-ink tracking-tight font-medium">
          {checks.length === 0
            ? 'Checking your setup...'
            : counts.error > 0
            ? `${counts.error} ${counts.error === 1 ? 'item needs' : 'items need'} your attention.`
            : counts.warn > 0
            ? `ARGUS works. ${counts.warn} ${counts.warn === 1 ? 'item is' : 'items are'} worth a look.`
            : 'Everything ARGUS needs is ready.'}
        </h1>
        <p className="text-[15px] text-ink-muted">
          Live checks of this device: engine, OPA gate, Ollama and model, autonomy gate, connected source, AWS identity safety and disk
          space.
        </p>
      </section>

      {/* Doctor checklist */}
      <section className="space-y-2" aria-label="Setup checklist">
        <div className="flex items-center justify-between pb-2 border-b border-ink-border">
          <h2 className="font-headline text-2xl text-ink font-medium">Checklist</h2>
          <div className="flex items-center gap-3 text-[12px] text-ink-muted">
            {generatedAt && <span>Checked {timeAgo(generatedAt)}</span>}
            <button
              type="button"
              onClick={loadDoctor}
              disabled={loading}
              className="inline-flex items-center gap-1 font-medium text-peacock hover:underline disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
              <span>Re-check</span>
            </button>
          </div>
        </div>

        {doctorFallback && (
          <div className="p-2.5 bg-mist/60 border border-ink-border rounded-control text-[12px] text-ink-muted flex items-start gap-2">
            <AlertCircle className="w-3.5 h-3.5 text-saffron-dark flex-shrink-0 mt-0.5" />
            <span>Showing basic checks from the engine status. {doctorFallback}</span>
          </div>
        )}

        <div className="divide-y divide-ink-border/50">
          {checks.map((ch) => {
            const st = STATE_STYLES[ch.state] || STATE_STYLES.info;
            return (
              <div key={ch.id} className="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3" data-testid={`doctor-${ch.id}`}>
                <div className="flex items-start gap-2.5 min-w-0">
                  <span className="mt-0.5">{st.icon}</span>
                  <div className="min-w-0">
                    <p className="text-[14px] font-medium text-ink">{ch.label}</p>
                    <p className="text-[12.5px] text-ink-muted break-words">{ch.detail}</p>
                  </div>
                </div>
                <div className="flex items-center gap-2 flex-shrink-0">
                  {ch.action && (
                    <button
                      type="button"
                      disabled={actionBusy === ch.id}
                      onClick={() => runAction(ch, ch.action as DoctorAction)}
                      className="px-3 py-1.5 rounded-control border border-ink-border bg-paper hover:bg-mist text-xs font-semibold text-peacock disabled:opacity-50"
                    >
                      {actionBusy === ch.id
                        ? 'Working...'
                        : copied === `action:${ch.id}`
                        ? 'Copied'
                        : ch.action.label}
                    </button>
                  )}
                  <span className={`px-2 py-0.5 rounded font-mono text-[10px] font-semibold ${st.badge}`}>{st.text}</span>
                </div>
              </div>
            );
          })}
        </div>

        {actionMsg && (
          <div
            className={`p-3 rounded-control text-[13px] font-medium border ${
              actionMsg.ok ? 'bg-verdigris/10 border-verdigris/30 text-verdigris' : 'bg-garnet/10 border-garnet/30 text-garnet'
            }`}
          >
            {actionMsg.text}
          </div>
        )}

        <div className="flex flex-wrap gap-2 pt-1">
          <button
            type="button"
            onClick={openOnboardingModal}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-control bg-peacock text-paper font-medium text-[13.5px] hover:bg-peacock-hover transition-colors shadow-sm"
          >
            <Cloud className="w-4 h-4" />
            <span>Scan Repo / AWS</span>
          </button>
          <button
            type="button"
            onClick={() => navigate('/downloads')}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-control border border-ink-border bg-paper hover:bg-mist text-ink font-medium text-[13.5px] transition-colors"
          >
            <span>Model onboarding</span>
          </button>
        </div>
      </section>

      {/* Scanner role helper */}
      <section id="scanner-role" className="bg-paper border border-ink-border rounded-2xl p-6 shadow-sm space-y-3 scroll-mt-4" aria-label="Scanner role helper">
        <div className="flex items-center gap-2">
          <Key className="w-5 h-5 text-forest" />
          <h2 className="font-headline text-xl font-medium text-ink">Read-only AWS scanner role</h2>
        </div>
        <p className="text-xs text-ink-muted max-w-3xl">
          Deploy this role in each AWS account ARGUS should scan. It grants control-plane metadata only (no S3 object reads, no
          secrets, no KMS decrypt) and can only be assumed with this install&apos;s external ID.
        </p>
        {roleError && !role && <p className="text-[12px] text-saffron-dark">{roleError}</p>}
        {role && (
          <div className="space-y-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-ink-muted">External ID:</span>
              <code className="px-1.5 py-0.5 bg-mist/60 border border-ink-border rounded font-mono text-ink">{role.external_id}</code>
              <button
                type="button"
                onClick={async () => {
                  if (await copyText(role.external_id)) flashCopied('extid');
                }}
                className="text-[11px] text-peacock hover:underline flex items-center gap-1"
              >
                <Copy className="w-3 h-3" />
                <span>{copied === 'extid' ? 'Copied' : 'Copy'}</span>
              </button>
            </div>
            {[
              { key: 'deploy', label: 'One account (AWS CLI + CloudFormation)', value: role.deploy_command },
              { key: 'stackset', label: 'Whole AWS Organization (StackSet)', value: role.stackset_command },
            ]
              .filter((c) => Boolean(c.value))
              .map((c) => (
                <div key={c.key} className="space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-ink">{c.label}</span>
                    <button
                      type="button"
                      onClick={async () => {
                        if (await copyText(c.value)) flashCopied(c.key);
                      }}
                      className="text-[11px] text-peacock hover:underline flex items-center gap-1"
                    >
                      <Copy className="w-3 h-3" />
                      <span>{copied === c.key ? 'Copied' : 'Copy'}</span>
                    </button>
                  </div>
                  <pre className="p-2.5 bg-ink text-paper rounded-control text-[10.5px] font-mono overflow-x-auto whitespace-pre-wrap break-all">
                    {c.value}
                  </pre>
                </div>
              ))}
            {role.role_arn_hint && (
              <p className="text-ink-muted">
                Then scan with role ARN <code className="font-mono">{role.role_arn_hint}</code> in <strong>Scan Repo / AWS</strong>.
              </p>
            )}
          </div>
        )}
      </section>

      {/* Scan history */}
      <section className="space-y-2" aria-label="Scan history">
        <div className="flex items-center justify-between pb-2 border-b border-ink-border">
          <h2 className="font-headline text-2xl text-ink font-medium">Recent scans</h2>
          {activeScans.length > 0 && (
            <span className="text-[12px] text-peacock font-medium">{activeScans.length} running</span>
          )}
        </div>
        {scansError ? (
          <p className="py-4 text-[13px] text-ink-muted">{scansError}</p>
        ) : scans.length === 0 ? (
          <p className="py-4 text-[13px] text-ink-muted">No scans yet.</p>
        ) : (
          <div className="divide-y divide-ink-border/50">
            {scans.slice(0, 10).map((sc) => (
              <div key={sc.scan_id} className="py-2.5 flex items-center justify-between gap-4 text-[13px]">
                <div className="min-w-0">
                  <p className="font-medium text-ink truncate">
                    {sc.source_type || 'scan'} · {sc.target || sc.scan_id}
                  </p>
                  <p className="font-mono text-[11px] text-ink-muted truncate">{sc.scan_id}</p>
                </div>
                <div className="text-right text-[12px] text-ink-muted flex-shrink-0">
                  <p className="tabular-nums">
                    {sc.findings_count ?? '—'} findings · {sc.nodes_count ?? '—'} nodes
                  </p>
                  <p>{sc.scanned_at ? timeAgo(sc.scanned_at) : sc.state || ''}</p>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <FooterTitleBlock
        scanId={scans[0]?.scan_id || 'no scan yet'}
        region={tenant.region || 'ap-south-1'}
        scannedTime={scans[0]?.scanned_at ? timeAgo(scans[0].scanned_at) : '—'}
        isOnDevice={true}
      />
    </div>
  );
};

export default SetupPage;
