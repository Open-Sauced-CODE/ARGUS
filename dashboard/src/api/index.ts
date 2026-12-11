import {
  GraphPayload,
  iamFindings,
  iamComp,
  iamRem,
  PrivacyReceipt,
  OverviewPayload,
  ArchitecturePayload,
  PipelineExecutionResult,
  TenantInfo,
  TenantConnectPayload,
  HealthPayload,
  LocalStatusPayload,
  ReleasesPayload,
  BenchmarksPayload,
  DocsPayload,
  ScanResultPayload,
  DiscoveredGguf,
  OllamaPullStatus,
  ScanJobStatus,
  ScanStartResponse,
  ScansPayload,
  AwsScanTarget,
  NodeMarksResponse,
  NodeMark,
  InventoryPayload,
  DoctorPayload,
  ScannerRolePayload,
  ExportPatchResult,
  OpenPrResult,
  CliFixResult,
  LastScanInfo,
  DataSourceKind,
  WorkflowRun,
} from '../types';

import { useFindingsStore } from '../store/findingsStore';
import { useWorkspaceStore, isServedByLocalAgent } from '../store/workspaceStore';
import rawGraph from '../mock/mockGraph.json';
import rawCompliance from '../mock/mockCompliance.json';
import rawInterdiction from '../mock/mockInterdiction.json';
import rawOverview from '../mock/mockOverview.json';
import rawReceipts from '../mock/mockReceipts.json';
import rawUser from '../mock/mockUser.json';
import rawReleases from '../mock/mockReleases.json';
import rawBenchmarks from '../mock/mockBenchmarks.json';
import rawFindings from '../mock/mockFindings.json';

export function getApiBase(): string {
  const { runtimeTarget, localEngineUrl, serverHealth } = useWorkspaceStore.getState();
  if (serverHealth?.runtime_mode === 'local_agent') {
    return '';
  }
  // A page served by a local agent carries its session token: talk to that same origin,
  // whatever port the agent bound (8742 by default, or a fallback port).
  if (typeof document !== 'undefined' && document.querySelector('meta[name="argus-token"]')) {
    return '';
  }
  if (runtimeTarget === 'local' && typeof window !== 'undefined') {
    const { hostname, port } = window.location;
    const isAlreadyLocal = (hostname === '127.0.0.1' || hostname === 'localhost') && port === '8742';
    if (!isAlreadyLocal) {
      return localEngineUrl.replace(/\/+$/, '');
    }
  }
  return '';
}

/**
 * True when the dashboard talks to an ARGUS local agent (served by it, pointed at it, or the
 * backend reported runtime_mode local_agent). Local views never fall back to bundled sample data:
 * failures are surfaced as errors and the workspace starts empty until the first scan.
 */
export function isLocalBackend(): boolean {
  const { runtimeTarget, serverHealth } = useWorkspaceStore.getState();
  return runtimeTarget === 'local' || serverHealth?.runtime_mode === 'local_agent' || isServedByLocalAgent();
}

/**
 * Per-launch session token of the ARGUS local agent. The local agent embeds it in
 * the index.html it serves (<meta name="argus-token">); the public portal has none.
 */
export function getSessionToken(): string {
  if (typeof document === 'undefined') return '';
  const meta = document.querySelector<HTMLMetaElement>('meta[name="argus-token"]');
  return meta?.content || '';
}

/** fetch() that carries the local-agent session token when one is available. */
export function apiFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const token = getSessionToken();
  if (!token) return fetch(url, init);
  const headers = new Headers(init.headers);
  headers.set('X-Argus-Token', token);
  return fetch(url, { ...init, headers });
}

/** Error raised by local-engine calls; carries the HTTP status and any structured body fields. */
export class ApiError extends Error {
  status: number;
  code?: string;
  body?: any;
  constructor(message: string, status: number, body?: any) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
    this.code = body?.code || body?.error_code;
  }
}

async function readJsonSafe(res: Response): Promise<any> {
  try {
    return await res.json();
  } catch {
    return null;
  }
}

function describeHttpFailure(endpoint: string, status: number, body: any, label?: string): string {
  if (body?.code === 'TOKEN_REQUIRED' && body?.message) return String(body.message);
  if (body?.error) return String(body.error);
  if (body?.message) return String(body.message);
  if (status === 404) {
    return `${label || endpoint} is not available on this ARGUS engine yet (404). Update the local agent to use this feature.`;
  }
  return `${label || endpoint} failed (${status})`;
}

/**
 * Strict JSON call to the active backend (local agent or showcase API). Never falls back to
 * bundled data: errors are thrown as ApiError so the UI can show them honestly.
 */
export async function apiJson<T>(
  endpoint: string,
  options: { method?: string; body?: any; label?: string; signal?: AbortSignal } = {}
): Promise<T> {
  const base = getApiBase();
  const init: RequestInit = {
    method: options.method || 'GET',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    signal: options.signal,
  };
  if (options.body !== undefined) init.body = JSON.stringify(options.body);
  let res: Response;
  try {
    res = await apiFetch(`${base}${endpoint}`, init);
  } catch (err: any) {
    if (err?.name === 'AbortError') throw err;
    throw new ApiError(
      `${options.label || 'Request'} failed: the ARGUS engine is not reachable (${err?.message || 'network error'}).`,
      0
    );
  }
  const body = await readJsonSafe(res);
  if (!res.ok) {
    throw new ApiError(describeHttpFailure(endpoint, res.status, body, options.label), res.status, body);
  }
  return body as T;
}

/**
 * GET from the active backend. On the public showcase, an unreachable API falls back to the
 * bundled (fictional) sample so the page still renders, and the data-source pill says so.
 * Against a local agent there is never a fallback: the error is thrown (and recorded for the
 * banner) so real results are never silently replaced by sample data.
 */
async function safeFetch<T>(endpoint: string, fallback: () => T, options?: RequestInit): Promise<T> {
  const base = getApiBase();
  const local = isLocalBackend();
  const ws = useWorkspaceStore.getState();
  let res: Response;
  try {
    res = await apiFetch(`${base}${endpoint}`, {
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
      },
      ...options,
    });
  } catch (err: any) {
    if (err?.name === 'AbortError') throw err;
    if (local) {
      const e = new ApiError(
        `The ARGUS local engine is not reachable (${err?.message || 'network error'}).`,
        0
      );
      ws.setDataError(e.message);
      throw e;
    }
    ws.setDataOrigin('fallback');
    return fallback();
  }
  if (!res.ok) {
    const body = await readJsonSafe(res);
    if (local) {
      const e = new ApiError(describeHttpFailure(endpoint, res.status, body), res.status, body);
      ws.setDataError(e.message);
      throw e;
    }
    console.warn(`API call ${endpoint} returned status ${res.status}; showing the bundled sample.`);
    ws.setDataOrigin('fallback');
    return fallback();
  }
  const data = (await res.json()) as T;
  ws.setDataOrigin('live');
  if (ws.dataError) ws.setDataError(null);
  return data;
}

// -----------------------------------------------------------------------------
// Finding state. Approving, exporting a patch or opening a pull request records a decision;
// ARGUS never deploys the change, so the finding stays open. Only a re-scan that covered the
// resource and no longer reports the finding closes it (remediation_status VERIFIED).
// Compliance scores come from the engine; the dashboard does not recompute them.
// -----------------------------------------------------------------------------

export function isFindingResolved(f: Pick<iamFindings, 'remediation_status' | 'lifecycle'>): boolean {
  return f.remediation_status === 'VERIFIED' || f.lifecycle?.state === 'closed';
}

/** The label to show for a finding's state (server lifecycle first, then a local equivalent). */
export function findingStateLabel(f: iamFindings): string {
  if (f.lifecycle?.label) return f.lifecycle.label;
  if (f.remediation_status === 'VERIFIED') return 'Fixed (confirmed by re-scan)';
  if (f.coverage_state === 'not_rechecked') return 'Open (last re-scan could not check it)';
  if (f.remediation_status === 'PR_OPENED') return 'Pull request opened, awaiting verification';
  if (f.remediation_status === 'BRANCH_CREATED') return 'Fix branch created, awaiting verification';
  if (f.remediation_status === 'PATCH_EXPORTED') return 'Patch exported, awaiting verification';
  if (f.auto_apply_status === 'APPROVED' || f.auto_apply_status === 'APPLIED') return 'Approved, awaiting verification';
  if (f.auto_apply_status === 'ESCALATED') return 'Escalated for expert review';
  return 'Open, needs review';
}

const EMPTY_GRAPH: GraphPayload = { nodes: [], edges: [] } as unknown as GraphPayload;

function emptyInterdiction(budget: number): iamRem {
  return {
    budget,
    baseline_likelihood: 0,
    residual_likelihood: 0,
    joint_reduction: 0,
    selected_findings: [],
    edges_interdicted: [],
    cost_spent: 0,
    attacker_shortest_path_cost: 0,
    baseline_path_cost: 0,
    selected_fixes: [],
    pareto_curve: [],
    metric: 'modeled_exposure',
  };
}

function applyProvenance(payload: { data_source?: DataSourceKind; last_scan?: LastScanInfo | null } | null | undefined) {
  if (!payload || typeof payload !== 'object') return;
  if (payload.data_source !== undefined || payload.last_scan !== undefined) {
    useWorkspaceStore.getState().setDataProvenance(payload.data_source, payload.last_scan);
  }
}

/** Initial graph for first render: empty against a local agent, the fictional sample on the showcase. */
export function getInitialGraph(): GraphPayload {
  if (isLocalBackend()) return JSON.parse(JSON.stringify(EMPTY_GRAPH));
  return JSON.parse(JSON.stringify(rawGraph));
}

export function getInitialCompliance(): iamComp[] {
  if (isLocalBackend()) return [];
  const allFindings = useFindingsStore.getState().findings;
  const baseRules: iamComp[] = JSON.parse(JSON.stringify(rawCompliance));
  const initialFindings = new Map<string, any>(
    (rawFindings as any[]).map((f) => [f.finding_id, f])
  );

  // Bundled sample: the base percentage covers every resource checked by the rule. Only a
  // finding closed by a (simulated) re-scan raises it; approval leaves it unchanged.
  return baseRules.map((rule) => {
    if (rule.is_visibility_flag) return rule;
    const ruleFindingIds = rule.finding_ids || [];
    const isActive = (f: any) => Boolean(f) && !isFindingResolved(f);
    const activeViolations = allFindings.filter(
      (f) => ruleFindingIds.includes(f.finding_id) && isActive(f)
    ).length;
    const initialActive = ruleFindingIds.filter((id) => isActive(initialFindings.get(id))).length;
    const basePct = rule.compliance_pct ?? rule.score_pct ?? 0;
    const closed = initialActive - Math.min(initialActive, activeViolations);
    const pct = initialActive > 0 ? Math.round(basePct + (100 - basePct) * (closed / initialActive)) : basePct;

    return {
      ...rule,
      compliance_pct: pct,
      score_pct: pct,
      failing_count: activeViolations,
      violations_count: activeViolations,
      status: activeViolations === 0 ? 'PASS' : rule.status,
    };
  });
}

export function getInitialInterdiction(budget = 3): iamRem {
  const clampedBudget = Math.max(0, Math.min(10, Math.round(budget)));
  if (isLocalBackend()) return emptyInterdiction(clampedBudget);
  const base = JSON.parse(JSON.stringify(rawInterdiction));
  const table = base.budget_table || {};
  const entry = table[String(clampedBudget)];

  if (entry) {
    const selectedFindings = entry.selected_fixes
      ? entry.selected_fixes.map((f: any) => f.finding_id)
      : [];

    return {
      budget: clampedBudget,
      baseline_likelihood: base.baseline_likelihood ?? 0.906,
      residual_likelihood: entry.residual_likelihood,
      selected_findings: selectedFindings,
      edges_interdicted: entry.edges_interdicted ?? [],
      cost_spent: entry.cost_spent ?? 0,
      attacker_shortest_path_cost: entry.attacker_shortest_path_cost ?? 1.2,
      baseline_path_cost: base.baseline_path_cost ?? 1.2,
      selected_fixes: entry.selected_fixes ?? [],
      pareto_curve: base.pareto_curve ?? [],
    };
  }

  // Fallback if not found
  return {
    budget: clampedBudget,
    baseline_likelihood: base.baseline_likelihood ?? 0.906,
    residual_likelihood: base.residual_likelihood ?? 0.586,
    selected_findings: base.selected_findings ?? [],
    edges_interdicted: base.edges_interdicted ?? [],
    cost_spent: base.cost_spent ?? 2,
    attacker_shortest_path_cost: base.attacker_shortest_path_cost ?? 5.8,
    baseline_path_cost: base.baseline_path_cost ?? 1.2,
    selected_fixes: [],
    pareto_curve: base.pareto_curve ?? [],
  };
}

const NUMBER_WORDS = [
  'Zero',
  'One',
  'Two',
  'Three',
  'Four',
  'Five',
  'Six',
  'Seven',
  'Eight',
  'Nine',
  'Ten',
];

export function getInitialOverview(budget = 3): OverviewPayload {
  if (isLocalBackend()) {
    return {
      scan_id: '',
      region: '',
      scanned_time: '',
      is_on_device: true,
      runtime_mode: 'local_agent',
      user_name: 'Your workspace',
      certified: false,
      headline: 'Loading your workspace…',
      subline: 'Reading the latest scan from the ARGUS local engine.',
      action_button_label: 'Review interdiction plan',
      auto_apply_threshold_pct: 95,
      waiting_findings: [],
      compliance: [],
      interdiction: emptyInterdiction(Math.max(0, Math.min(10, Math.round(budget)))),
      pending_approvals_count: 0,
      graph_summary: { total_nodes: 0, total_edges: 0 },
    };
  }
  const interdiction = getInitialInterdiction(budget);
  const compliance = getInitialCompliance();
  const approvals = useFindingsStore.getState().getPendingFindings();

  const k = interdiction.budget;
  const word = NUMBER_WORDS[k] || String(k);
  const totalReduction = interdiction.baseline_likelihood - interdiction.residual_likelihood;
  const topFixReduction = interdiction.selected_fixes?.[0]?.marginal_reduction ?? 0;

  let headline: string;
  if (k === 0) {
    headline = 'Select an interdiction budget to eliminate attack paths.';
  } else if (totalReduction > 0 && topFixReduction >= totalReduction / 2) {
    headline = 'One fix removes most of your exposure.';
  } else if (k === 1) {
    headline = 'One fix removes most of your exposure.';
  } else {
    headline = `${word} fixes remove most of your exposure.`;
  }

  const baselinePct = Math.round(interdiction.baseline_likelihood * 100);
  const residualPct = Math.round(interdiction.residual_likelihood * 100);
  const subline = `Modelled attack likelihood drops from ${baselinePct}% to ${residualPct}%.`;
  const waitingFindings = approvals.slice(0, 4);

  return {
    scan_id: rawOverview.scan_id,
    region: 'ap-south-1 (Mumbai, India)',
    scanned_time: rawOverview.scanned_time,
    is_on_device: true,
    user_name: (rawUser as any).display_name || 'Guest',
    certified: false,
    headline,
    subline,
    action_button_label: 'Review interdiction plan',
    auto_apply_threshold_pct: 95,
    waiting_findings: waitingFindings,
    compliance,
    interdiction,
    pending_approvals_count: approvals.length,
    graph_summary: rawOverview.graph_summary,
  };
}

// -----------------------------------------------------------------------------
// ASYNCHRONOUS API CALLS WITH LIVE BACKEND CONNECTION & LOCAL FALLBACK
// -----------------------------------------------------------------------------

export async function getOverview(budget = 3): Promise<OverviewPayload> {
  let live = true;
  const data = await safeFetch<OverviewPayload>(`/api/overview?budget=${budget}`, () => {
    live = false;
    return getInitialOverview(budget);
  });
  if (live) applyProvenance(data);
  return data;
}

export async function getGraph(): Promise<GraphPayload> {
  return safeFetch('/api/graph', () => getInitialGraph());
}

export async function getFindings(): Promise<iamFindings[]> {
  const remote = await safeFetch<iamFindings[] | null>('/api/findings', () => null);
  if (remote && Array.isArray(remote)) {
    // Sync store with live backend state (including empty clean-scan arrays in local mode)
    useFindingsStore.setState({ findings: remote });
    return remote;
  }
  return useFindingsStore.getState().findings;
}

export async function getFinding(id: string): Promise<iamFindings | null> {
  let remote: iamFindings | null = null;
  try {
    remote = await safeFetch<iamFindings | null>(`/api/findings/${encodeURIComponent(id)}`, () => null);
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
  if (remote) return remote;
  if (isLocalBackend()) return null;
  const finding = useFindingsStore.getState().findings.find((f) => f.finding_id === id);
  return finding ? JSON.parse(JSON.stringify(finding)) : null;
}

export async function getCompliance(): Promise<iamComp[]> {
  const rules = await safeFetch<iamComp[]>('/api/compliance', () => getInitialCompliance());
  return Array.isArray(rules) ? rules : [];
}

export async function getInterdiction(budget = 3): Promise<iamRem> {
  return safeFetch(`/api/interdiction?budget=${budget}`, () => getInitialInterdiction(budget));
}

export async function getApprovals(): Promise<iamFindings[]> {
  const remote = await safeFetch<iamFindings[] | null>('/api/approvals', () => null);
  if (remote && Array.isArray(remote)) {
    return remote;
  }
  return useFindingsStore.getState().getPendingFindings();
}

/**
 * Record a human approval. Approval never deploys anything; it only records the decision.
 * Errors from the engine are surfaced. Only when no API is reachable at all (offline demo
 * data) is the decision kept in this browser, and the result says so (`offline: true`).
 */
export async function approveFinding(
  id: string, reviewDigest?: string
): Promise<{ success: boolean; finding?: iamFindings; offline?: boolean }> {
  const base = getApiBase();
  const { bumpWorkspaceRevision } = useWorkspaceStore.getState();
  let res: Response;
  try {
    res = await apiFetch(`${base}/api/approvals/${encodeURIComponent(id)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ finding_id: id, review_digest: reviewDigest }),
    });
  } catch (err: any) {
    const { dataOrigin } = useWorkspaceStore.getState();
    if (isLocalBackend() || dataOrigin !== 'fallback') {
      throw new Error(`Approval was not recorded: the ARGUS engine is not reachable (${err?.message || 'network error'}).`);
    }
    const fallback = useFindingsStore.getState().approveFinding(id);
    bumpWorkspaceRevision();
    return { ...fallback, offline: true };
  }
  const body = await readJsonSafe(res);
  if (!res.ok) {
    throw new Error(describeHttpFailure('/api/approvals', res.status, body, 'Approval'));
  }
  if (body?.finding && typeof body.finding === 'object') {
    upsertFindingInStore(body.finding as iamFindings);
  } else {
    useFindingsStore.setState((state) => ({
      findings: state.findings.map((f) =>
        f.finding_id === id ? { ...f, auto_apply_status: 'APPROVED', status: 'APPROVED' as any } : f
      ),
    }));
  }
  bumpWorkspaceRevision();
  return { success: true, finding: body?.finding };
}

/** Replace one finding in the shared store (after approve / export / PR responses). */
export function upsertFindingInStore(finding: iamFindings): void {
  if (!finding?.finding_id) return;
  useFindingsStore.setState((state) => {
    const exists = state.findings.some((f) => f.finding_id === finding.finding_id);
    return {
      findings: exists
        ? state.findings.map((f) => (f.finding_id === finding.finding_id ? { ...f, ...finding } : f))
        : [...state.findings, finding],
    };
  });
}

export async function getReceipt(findingId: string): Promise<PrivacyReceipt | null> {
  let remote: PrivacyReceipt | null = null;
  try {
    remote = await safeFetch<PrivacyReceipt | null>(`/api/receipts/${encodeURIComponent(findingId)}`, () => null);
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
  if (remote) return remote;
  if (isLocalBackend()) return null;
  const receipt = (rawReceipts as unknown as PrivacyReceipt[]).find(
    (r) => r.finding_id === findingId
  );
  return receipt ? JSON.parse(JSON.stringify(receipt)) : null;
}

export async function getReceipts(): Promise<PrivacyReceipt[]> {
  return safeFetch('/api/receipts', () => JSON.parse(JSON.stringify(rawReceipts as unknown as PrivacyReceipt[])));
}

export async function getArchitecture(): Promise<ArchitecturePayload> {
  return safeFetch('/api/architecture', () => ({
    title: 'ARGUS architecture and deployment',
    runtime_mode: 'cloud_showcase',
    case_study: {
      startup_name: 'SwasthyaPay Technologies Pvt Ltd (fictional sample)',
      industry: 'Health-payments startup (invented for the sample workspace)',
      headquarters: 'Fictional',
      cloud_region: 'AWS ap-south-1 (Mumbai)',
      problem_statement:
        'An invented startup used to populate the showcase. Its Terraform contains common misconfigurations. None of its data is real and no outcome figures are reported for it.',
      before_argus: {
        note: "The sample's findings, compliance checks and attack paths are shown on the Overview, Map and Compliance pages.",
      },
      after_argus: {
        note: 'Not measured. ARGUS has no customer deployments to report outcomes from.',
      },
    },
    hybrid_topology: {
      cloud_portal: {
        name: 'AWS Free Tier Showcase Portal',
        endpoint: 'http://13.201.224.53/',
        instance: 'EC2 t3.micro (ap-south-1 Mumbai, 1 GB RAM)',
        stores_customer_secrets: false,
        capabilities: [
          'Fictional sample workspace (SwasthyaPay)',
          'Sample pipeline run (6 stages)',
          'Research results (/results)',
          'Documentation (/docs)',
          'Desktop downloads and local-agent probe (/downloads)',
        ],
      },
      local_engine: {
        name: 'Local Windows / Private VPC Engine',
        endpoint: 'http://127.0.0.1:8742',
        stores_customer_secrets: false,
        zero_egress: true,
        capabilities: [
          'Local Terraform (.tf) & AWS Read-Only boto3 Scanner (iam_guard checked)',
          'In-Memory Cartography Session + NetworkX Attack Graph + PuLP/SciPy MILP',
          'Fernet SQLite Privacy Airlock (vault.db) + Presidio/Secret Scrubbers',
          'Tier 0 Deterministic Templates + Local Ollama (argus-m1-sft)',
          'Bundled OPA Rego Verification Gate + Terraform .patch / Audit ZIP Export',
        ],
      },
      browser_bridge: {
        protocol: 'Direct Client-Side Loopback (CORS + Chrome Private Network Access)',
        description:
          'Viewer switches from Cloud Demo to Local Engine (127.0.0.1:8742) directly inside the browser; private cloud data never transits EC2.',
      },
    },
    pipeline_layers: [
      {
        layer: 1,
        name: 'Cloud IaC & Topology Ingestion',
        components: ['AWS Read-Only boto3 (iam_guard)', 'Terraform HCL Parser', 'In-Memory Cartography Session'],
        purpose: "Builds the identity, permission and resource graph on the agent's machine from Terraform and read-only AWS calls.",
      },
      {
        layer: 2,
        name: 'Privacy Airlock',
        components: ['Fernet Encrypted TokenVault', 'Presidio & Secret Scrubbers', 'SHA-256 Leak-Check Receipts'],
        purpose: 'Projects only Rego-declared attributes and tokenizes account numbers, ARNs, and credentials before synthesis.',
      },
      {
        layer: 3,
        name: 'Risk & Interdiction Engine',
        components: ['Personalized PageRank (PPR)', 'SciPy / PuLP MILP Solver', 'Independent Dijkstra Verifier'],
        purpose: 'Chooses up to K changes that most reduce modeled exposure from entry points to sensitive resources.',
      },
      {
        layer: 4,
        name: 'On-Device Model Synthesis (M1)',
        components: ['Tier 0 deterministic templates', 'Ollama on 127.0.0.1:11434 (optional)', 'argus-m1-sft (Qwen3.5-4B Q4_K_M)'],
        purpose: 'Drafts Patch-IR JSON on the same machine. Templates cover common rules; the local model is used when installed.',
      },
      {
        layer: 5,
        name: 'Automated Verification Gate',
        components: ['Open Policy Agent (opa.exe Rego)', 'Intent & No-New-Principal Checks', 'M2 LTT Decision Guardrail'],
        purpose: 'Rejects drafts that break policy, delete resources or add principals. Every fix still needs human approval.',
      },
      {
        layer: 6,
        name: 'Terraform Diff & Audit Exporter',
        components: ['Unified .patch HCL Writer', 'DPDP Compliance Scorecard', 'Auditor ZIP Evidence Bundle'],
        purpose: 'Exports reviewable Terraform patches, technical compliance evidence and an audit bundle.',
      },
    ],
    deployment_options: [
      {
        type: 'Local agent on your workstation (available)',
        cost: 'Your own machine',
        description: 'Scanning, planning, fix drafting and the OPA gate run on 127.0.0.1:8742. The public showcase holds only the fictional sample.',
      },
      {
        type: 'Agent on a private VM in your AWS account (planned)',
        cost: 'Your own compute',
        description: 'Not yet packaged or tested. The agent needs no inbound access; the intended setup runs it in a private subnet with the read-only scanner role.',
      },
      {
        type: 'Pull-request check in CI (planned)',
        cost: 'Your CI minutes',
        description: 'Not yet available. The pipeline can be run from the command line today; a packaged CI check that comments on pull requests is planned.',
      },
    ],
  }));
}

/** Sample scenarios exist only on the showcase; the local agent refuses them (403 SAMPLE_ONLY). */
export async function runLivePipeline(scenario: string = 'encryption'): Promise<PipelineExecutionResult> {
  const res = await apiFetch(`${getApiBase()}/api/pipeline/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scenario }),
  });
  if (!res.ok) {
    const body = await readJsonSafe(res);
    throw new ApiError(describeHttpFailure('/api/pipeline/run', res.status, body, 'Sample pipeline run'), res.status, body);
  }
  const data = await res.json();
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return data;
}

export async function resetPipeline(): Promise<void> {
  const res = await apiFetch(`${getApiBase()}/api/pipeline/reset`, { method: 'POST' });
  if (!res.ok) {
    const body = await readJsonSafe(res);
    throw new ApiError(describeHttpFailure('/api/pipeline/reset', res.status, body, 'Sample reset'), res.status, body);
  }
  useFindingsStore.getState().resetFindings();
  useWorkspaceStore.getState().bumpWorkspaceRevision();
}

/** Live health probe of the active backend. Returns null when it is unreachable; records the result. */
export async function getHealth(): Promise<HealthPayload | null> {
  const ws = useWorkspaceStore.getState();
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 4000);
  try {
    const res = await apiFetch(`${getApiBase()}/api/health`, {
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
    if (!res.ok) {
      ws.setHealthCheck(false);
      return null;
    }
    const body = (await res.json()) as HealthPayload;
    ws.setHealthCheck(body?.status === 'healthy' || Boolean(body?.status));
    return body;
  } catch {
    ws.setHealthCheck(false);
    return null;
  } finally {
    clearTimeout(timeout);
  }
}

export async function getReleases(): Promise<ReleasesPayload> {
  return safeFetch<ReleasesPayload>('/api/releases', () => JSON.parse(JSON.stringify(rawReleases)));
}

export async function getBenchmarks(): Promise<BenchmarksPayload> {
  return safeFetch<BenchmarksPayload>('/api/benchmarks', () => JSON.parse(JSON.stringify(rawBenchmarks)));
}

export async function getDocsSpec(): Promise<DocsPayload> {
  return safeFetch<DocsPayload>('/api/docs', () => ({
    title: 'ARGUS Enterprise & Developer Documentation',
    hybrid_layers: [
      {
        layer: '1. Public Cloud Showcase Portal',
        host: 'AWS EC2 t3.micro (ap-south-1 Mumbai, 13.201.224.53)',
        role: 'Fictional sample workspace, 6-stage pipeline visualizer, benchmark results, documentation and desktop downloads.',
        data_boundary: 'Zero customer secrets. Static React SPA + synthetic SwasthyaPay demo.',
      },
      {
        layer: '2. Local Windows / VPC Execution Engine',
        host: '127.0.0.1:8742 (Customer Laptop or Private Subnet)',
        role: 'Real Terraform & AWS boto3 scanners (iam_guard checked), NetworkX + MILP, Fernet Vault Airlock, Ollama argus-m1-sft, bundled opa.exe, .patch exporter.',
        data_boundary: 'Scan results stay on the machine running the agent. The agent calls AWS read-only APIs and git hosts you choose; it sends nothing to the showcase or to any ARGUS-operated service.',
      },
      {
        layer: '3. Hybrid Browser Bridge',
        host: 'Client Browser (Chrome / Edge Private Network Access)',
        role: 'Lets CISOs on 13.201.224.53 switch directly to 127.0.0.1:8742 when local engine is running without routing private payloads through EC2.',
        data_boundary: 'Browser <-> Loopback 127.0.0.1 only.',
      },
    ],
    dpdp_rule_matrix: [
      {
        dpdp_rule: 'Rule 6(1)(a) — Encryption at Rest & Transit',
        rego_files: ['policy/dpdp/rule6a.rego', 'policy/dpdp/rule6a_rds.rego'],
        rule_ids: ['dpdp.rule6a', 'dpdp.rule6a_rds', 'cis.s3_default_encryption'],
        technical_check: 'S3 buckets and RDS instances holding personal data must enforce AES256/aws:kms encryption.',
        tier: 'T0 Template / T1 M1',
      },
      {
        dpdp_rule: 'Rule 6 — Public Access & Network Perimeter',
        rego_files: ['policy/dpdp/rule6_public.rego', 'policy/dpdp/rule6_access_sg.rego'],
        rule_ids: ['dpdp.rule6_public_exposure', 'dpdp.rule6_sg_open_ingress', 'cis.s3_public_access_block'],
        technical_check: 'Enforce all 4 S3 Public Access Block booleans; block 0.0.0.0/0 on sensitive ports (22, 3389, 3306, 5432, etc.).',
        tier: 'T0 Template / T1 M1',
      },
      {
        dpdp_rule: 'Rule 6 — Recoverability & Access MFA',
        rego_files: ['policy/dpdp/rule6_versioning.rego', 'policy/dpdp/rule6_mfa.rego'],
        rule_ids: ['dpdp.rule6_versioning', 'dpdp.rule6_account_mfa'],
        technical_check: 'Personal-data buckets require versioning Enabled; account-level MFA must be active.',
        tier: 'T0 Template / T3 Review',
      },
      {
        dpdp_rule: 'Rule 6 & Rule 7 — Logging & 72h Breach Readiness',
        rego_files: ['policy/dpdp/rule6_logging.rego', 'policy/dpdp/rule7_detection.rego'],
        rule_ids: ['dpdp.rule6_logging', 'dpdp.rule7_detection'],
        technical_check: 'S3 server access logging, CloudTrail, and GuardDuty must remain enabled for forensic traceability.',
        tier: 'T0 Template / T1 M1',
      },
      {
        dpdp_rule: 'Rule 8 — Data Minimization & Retention',
        rego_files: ['policy/dpdp/rule8_lifecycle.rego'],
        rule_ids: ['dpdp.rule8_lifecycle'],
        technical_check: 'Buckets storing personal data must configure an enabled lifecycle expiration rule.',
        tier: 'T0 Template',
      },
      {
        dpdp_rule: 'Rule 15 — Cross-Border Transfer Visibility',
        rego_files: ['policy/dpdp/rule15_region.rego'],
        rule_ids: ['dpdp.rule15_region'],
        technical_check: 'Permissive visibility flag (warn, never hard-fail) highlighting personal-data buckets outside ap-south-1.',
        tier: 'Visibility Flag',
      },
    ],
    iam_guard_forbidden_sample: [
      's3:GetObject',
      's3:GetObjectVersion',
      'secretsmanager:GetSecretValue',
      'ssm:GetParameter',
      'kms:Decrypt',
      'dynamodb:GetItem',
      'dynamodb:Query',
      'rds-data:ExecuteStatement',
      'athena:StartQueryExecution',
    ],
    patch_ir_schema: {
      required: ['finding_id', 'resource_ref', 'ops', 'rationale_ref'],
      ops_enum: [
        'set_attr',
        'add_policy_statement',
        'remove_policy_statement',
        'restrict_cidr',
        'enable_feature',
        'set_lifecycle_rule',
        'escalate',
      ],
    },
  }));
}

export async function probeLocalEngine(url = 'http://127.0.0.1:8742'): Promise<LocalStatusPayload | null> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 2800);
  try {
    const res = await apiFetch(`${url.replace(/\/+$/, '')}/api/local/status`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
    if (!res.ok) return null;
    const data = (await res.json()) as LocalStatusPayload;
    return data.can_scan_local ? data : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timeout);
  }
}

export async function getLocalStatus(): Promise<LocalStatusPayload> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/status`, { headers: { Accept: 'application/json' } });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Local status failed (${res.status})`);
  }
  applyProvenance(body);
  return body as LocalStatusPayload;
}

export async function scanTerraformApi(directory: string, region = 'ap-south-1', orgName?: string): Promise<ScanResultPayload> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/scan/terraform`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ directory, region, orgName }),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Terraform scan failed (${res.status})`);
  }
  await getFindings().catch(() => {});
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return body as ScanResultPayload;
}

export async function scanAwsApi(payload: {
  profile?: string;
  roleArn?: string;
  externalId?: string;
  region?: string;
  orgName?: string;
}): Promise<ScanResultPayload> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/scan/aws`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `AWS scan failed (${res.status})`);
  }
  await getFindings().catch(() => {});
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return body as ScanResultPayload;
}

export async function importLocalModelApi(ggufPath: string, modelName = 'argus-m1-sft'): Promise<{ success: boolean; model_name: string; template_source?: string; stdout?: string }> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/models/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ggufPath, modelName }),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Model import failed (${res.status})`);
  }
  return body;
}

export async function getDiscoveredModelsApi(): Promise<{
  ggufs: DiscoveredGguf[];
  ollama: LocalStatusPayload['ollama'];
  pull_status: OllamaPullStatus;
}> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/models/discovered`, { headers: { Accept: 'application/json' } });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Model discovery failed (${res.status})`);
  }
  return body;
}

export async function pullOllamaModelApi(model: string): Promise<OllamaPullStatus> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/models/pull`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model }),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Ollama pull failed (${res.status})`);
  }
  return body as OllamaPullStatus;
}

export async function getPullStatusApi(): Promise<OllamaPullStatus> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/models/pull-status`, { headers: { Accept: 'application/json' } });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Pull status failed (${res.status})`);
  }
  return body as OllamaPullStatus;
}

export async function startOllamaApi(): Promise<LocalStatusPayload['ollama']> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/ollama/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Failed to start Ollama (${res.status})`);
  }
  return body.ollama as LocalStatusPayload['ollama'];
}

export async function getAwsProfilesApi(): Promise<string[]> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/aws-profiles`, { headers: { Accept: 'application/json' } });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Failed to read AWS profiles (${res.status})`);
  }
  return Array.isArray(body?.profiles) ? body.profiles : [];
}

export async function pickLocalFolderApi(initialDir?: string): Promise<string | null> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/dialog/folder`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initialDir }),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `Folder dialog failed (${res.status})`);
  }
  return body?.selected || null;
}

export async function pickLocalFileApi(initialDir?: string): Promise<string | null> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/local/dialog/file`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initialDir }),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `File dialog failed (${res.status})`);
  }
  return body?.selected || null;
}

export async function scanGithubRepoApi(payload: {
  repoUrl: string;
  branch?: string;
  subpath?: string;
  region?: string;
  orgName?: string;
}): Promise<ScanResultPayload> {
  const base = getApiBase();
  const res = await apiFetch(`${base}/api/scan/github`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body?.message || body?.error || `GitHub Terraform scan failed (${res.status})`);
  }
  await getFindings().catch(() => {});
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return body as ScanResultPayload;
}

export async function exportFindingPatchApi(findingId: string): Promise<ExportPatchResult> {
  const body = await apiJson<ExportPatchResult>(`/api/approvals/${encodeURIComponent(findingId)}/export-patch`, {
    method: 'POST',
    body: {},
    label: 'Patch export',
  });
  if (body?.finding) upsertFindingInStore(body.finding);
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return body;
}

export function getAuditExportUrl(): string {
  const token = getSessionToken();
  const suffix = token ? `?argus_token=${encodeURIComponent(token)}` : '';
  return `${getApiBase()}/api/audit/export${suffix}`;
}

const SAMPLE_NODES = ((rawGraph as any).nodes || []).length;
const SAMPLE_EDGES = ((rawGraph as any).edges || []).length;
const SAMPLE_RULES = (rawCompliance as any[]).length;
// Mean of the sample's scored rules (the visibility-only residency flag is not scored).
const SAMPLE_SCORE = (() => {
  const scored = (rawCompliance as any[]).filter((r) => !r.is_visibility_flag && typeof r.score_pct === 'number');
  return scored.length ? Math.round(scored.reduce((a, r) => a + r.score_pct, 0) / scored.length) : 0;
})();

export async function connectTenantApi(payload: TenantConnectPayload): Promise<TenantInfo> {
  const raw = await safeFetch<any>(
    '/api/tenant/connect',
    () => ({
      tenantId: 'tnt_in_9021',
      orgName: payload.orgName,
      awsAccountId: '',
      region: payload.region,
      iamRoleArn: '',
      externalId: '',
      ollamaEndpoint: '',
      status: 'ACTIVE' as const,
      nodesDiscovered: SAMPLE_NODES,
      edgesDiscovered: SAMPLE_EDGES,
      rulesEvaluated: SAMPLE_RULES,
      dpdpScore: SAMPLE_SCORE,
      connectedAt: new Date().toISOString(),
    }),
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  const t = raw?.tenant || raw || {};
  return {
    tenantId: t.tenantId || t.tenant_id || 'tnt_in_9021',
    orgName: t.orgName || t.org_name || payload.orgName,
    awsAccountId: t.awsAccountId || t.aws_account_id || '',
    region: t.region || payload.region,
    iamRoleArn: t.iamRoleArn || t.iam_role_arn || '',
    externalId: t.externalId || t.external_id || '',
    ollamaEndpoint: t.ollamaEndpoint || t.ollama_endpoint || '',
    status: (t.status || 'ACTIVE') as any,
    nodesDiscovered: t.nodesDiscovered ?? t.nodes_discovered ?? SAMPLE_NODES,
    edgesDiscovered: t.edgesDiscovered ?? t.edges_discovered ?? SAMPLE_EDGES,
    rulesEvaluated: t.rulesEvaluated ?? t.rules_evaluated ?? SAMPLE_RULES,
    dpdpScore: t.dpdpScore ?? t.dpdp_score ?? SAMPLE_SCORE,
    connectedAt: t.connectedAt || t.connected_at || new Date().toISOString(),
  };
}

export async function getTenantStatusApi(): Promise<TenantInfo> {
  const raw = await safeFetch<any>('/api/tenant/status', () => ({
    tenantId: 'tnt_in_9021',
    orgName: 'SwasthyaPay Technologies Pvt Ltd',
    awsAccountId: '987654321098',
    region: 'ap-south-1',
    iamRoleArn: 'arn:aws:iam::987654321098:role/argus-audit-role',
    externalId: 'argus-tnt-9021-mumbai',
    ollamaEndpoint: 'http://localhost:11434',
    status: 'ACTIVE' as const,
    nodesDiscovered: SAMPLE_NODES,
    edgesDiscovered: SAMPLE_EDGES,
    rulesEvaluated: SAMPLE_RULES,
    dpdpScore: SAMPLE_SCORE,
    connectedAt: '2026-11-21T10:00:00Z',
  }));
  const t = raw?.tenant || raw || {};
  return {
    tenantId: t.tenantId || t.tenant_id || 'tnt_in_9021',
    orgName: t.orgName || t.org_name || 'SwasthyaPay Technologies Pvt Ltd',
    awsAccountId: t.awsAccountId || t.aws_account_id || '987654321098',
    region: t.region || 'ap-south-1',
    iamRoleArn: t.iamRoleArn || t.iam_role_arn || 'arn:aws:iam::987654321098:role/argus-audit-role',
    externalId: t.externalId || t.external_id || 'argus-tnt-9021-mumbai',
    ollamaEndpoint: t.ollamaEndpoint || t.ollama_endpoint || 'http://localhost:11434',
    status: (t.status || 'ACTIVE') as any,
    nodesDiscovered: t.nodesDiscovered ?? t.nodes_discovered ?? SAMPLE_NODES,
    edgesDiscovered: t.edgesDiscovered ?? t.edges_discovered ?? SAMPLE_EDGES,
    rulesEvaluated: t.rulesEvaluated ?? t.rules_evaluated ?? SAMPLE_RULES,
    dpdpScore: t.dpdpScore ?? t.dpdp_score ?? SAMPLE_SCORE,
    connectedAt: t.connectedAt || t.connected_at || '2026-11-21T10:00:00Z',
  };
}


// -----------------------------------------------------------------------------
// LOCAL AGENT: ASYNC SCAN JOBS, HISTORY, RESCAN (contract §3)
// -----------------------------------------------------------------------------

export interface TerraformScanRequest {
  directory: string;
  region?: string;
  orgName?: string;
}

export interface TfplanScanRequest {
  planPath?: string;
  planJson?: any;
  region?: string;
  orgName?: string;
}

export interface GithubScanRequest {
  repoUrl: string;
  branch?: string;
  subpath?: string;
  region?: string;
  orgName?: string;
}

export interface AwsScanRequest {
  assetAdvisories?: boolean;
  profile?: string;
  roleArn?: string;
  externalId?: string;
  region?: string;
  regions?: string[];
  targets?: AwsScanTarget[];
  orgName?: string;
}

/**
 * Result of starting a scan: either an async job id to poll, or (older engines that ignore
 * `async`) an already finished synchronous result.
 */
export type ScanStartOutcome =
  | { kind: 'job'; scan_id: string }
  | { kind: 'done'; result: ScanResultPayload };

function toScanStartOutcome(body: any): ScanStartOutcome {
  if (body && typeof body.scan_id === 'string' && typeof body.state === 'string' && !('findings_count' in body)) {
    return { kind: 'job', scan_id: body.scan_id };
  }
  return { kind: 'done', result: body as ScanResultPayload };
}

export async function startScanJob(
  source: 'terraform' | 'tfplan' | 'github' | 'aws',
  payload: TerraformScanRequest | TfplanScanRequest | GithubScanRequest | AwsScanRequest
): Promise<ScanStartOutcome> {
  const labels: Record<string, string> = {
    terraform: 'Terraform scan',
    tfplan: 'Terraform plan scan',
    github: 'GitHub Terraform scan',
    aws: 'AWS scan',
  };
  const body = await apiJson<ScanStartResponse | ScanResultPayload>(`/api/scan/${source}`, {
    method: 'POST',
    body: { ...payload, async: true },
    label: labels[source],
  });
  return toScanStartOutcome(body);
}

export async function getScanStatus(scanId: string, signal?: AbortSignal): Promise<ScanJobStatus> {
  return apiJson<ScanJobStatus>(`/api/scan/${encodeURIComponent(scanId)}/status`, {
    label: 'Scan status',
    signal,
  });
}

export async function getScansApi(): Promise<ScansPayload> {
  const body = await apiJson<ScansPayload>('/api/scans', { label: 'Scan history' });
  return {
    scans: Array.isArray(body?.scans) ? body.scans : [],
    active: Array.isArray(body?.active) ? body.active : [],
  };
}

export async function rescanApi(): Promise<ScanStartOutcome> {
  const body = await apiJson<any>('/api/scan/rescan', {
    method: 'POST',
    body: { async: true },
    label: 'Re-scan',
  });
  return toScanStartOutcome(body);
}

/**
 * Poll a scan job every `intervalMs` until it leaves the running state. `onUpdate` receives
 * every status. Resolves with the final status; rejects only on abort. Transient status
 * errors are retried a few times before being reported as a failed status.
 */
export async function pollScanJob(
  scanId: string,
  onUpdate: (status: ScanJobStatus) => void,
  options: { intervalMs?: number; signal?: AbortSignal } = {}
): Promise<ScanJobStatus> {
  const interval = options.intervalMs ?? 700;
  let consecutiveErrors = 0;
  for (;;) {
    if (options.signal?.aborted) throw new DOMException('Polling aborted', 'AbortError');
    try {
      const st = await getScanStatus(scanId, options.signal);
      consecutiveErrors = 0;
      onUpdate(st);
      if (st.state !== 'running') return st;
    } catch (err: any) {
      if (err?.name === 'AbortError') throw err;
      consecutiveErrors += 1;
      if (consecutiveErrors >= 5 || (err instanceof ApiError && err.status === 404)) {
        const failed: ScanJobStatus = {
          scan_id: scanId,
          state: 'failed',
          stage: 'queued',
          progress: 0,
          counts: {},
          warnings: [],
          error: err?.message || 'Could not read scan status.',
        };
        onUpdate(failed);
        return failed;
      }
    }
    await new Promise<void>((resolve, reject) => {
      const t = setTimeout(resolve, interval);
      options.signal?.addEventListener(
        'abort',
        () => {
          clearTimeout(t);
          reject(new DOMException('Polling aborted', 'AbortError'));
        },
        { once: true }
      );
    });
  }
}

/** Reload every store the pages read from after a scan / rescan / marks change finished. */
export async function refreshWorkspaceAfterScan(): Promise<void> {
  const ws = useWorkspaceStore.getState();
  await Promise.all([
    getFindings().catch(() => undefined),
    getLocalStatus()
      .then((st) => ws.setLocalEngineDetected(true, st))
      .catch(() => undefined),
  ]);
  useWorkspaceStore.getState().bumpWorkspaceRevision();
}

/** Findings plus the list of findings a re-scan verified as fixed. */
export async function getFindingsWithVerified(): Promise<{ findings: iamFindings[]; verified: iamFindings[] }> {
  const body = await apiJson<any>('/api/findings?include_verified=1', { label: 'Findings' });
  if (Array.isArray(body)) {
    return {
      findings: body.filter((f: iamFindings) => f.remediation_status !== 'VERIFIED'),
      verified: body.filter((f: iamFindings) => f.remediation_status === 'VERIFIED'),
    };
  }
  return {
    findings: Array.isArray(body?.findings) ? body.findings : [],
    verified: Array.isArray(body?.verified_findings)
      ? body.verified_findings
      : Array.isArray(body?.verified)
      ? body.verified
      : [],
  };
}

// -----------------------------------------------------------------------------
// LOCAL AGENT: NODE MARKS, INVENTORY, DOCTOR, SCANNER ROLE
// -----------------------------------------------------------------------------

export async function getNodeMarksApi(): Promise<Record<string, NodeMark>> {
  const body = await apiJson<NodeMarksResponse>('/api/graph/marks', { label: 'Node marks' });
  return body?.marks && typeof body.marks === 'object' ? body.marks : {};
}

export async function setNodeMarksApi(nodeId: string, mark: NodeMark): Promise<NodeMarksResponse> {
  return apiJson<NodeMarksResponse>(`/api/graph/nodes/${encodeURIComponent(nodeId)}/marks`, {
    method: 'POST',
    body: mark,
    label: 'Saving node mark',
  });
}

export async function getInventoryApi(): Promise<InventoryPayload> {
  const body = await apiJson<InventoryPayload>('/api/inventory', { label: 'Inventory' });
  return {
    rows: Array.isArray(body?.rows) ? body.rows : [],
    summary: {
      by_type: body?.summary?.by_type || {},
      by_account: body?.summary?.by_account || {},
      by_region: body?.summary?.by_region || {},
      by_source: body?.summary?.by_source || {},
    },
    last_scan: body?.last_scan ?? null,
    warnings: Array.isArray(body?.warnings) ? body.warnings : [],
    coverage: body?.coverage ?? null,
    coverage_summary: body?.coverage_summary ?? null,
  };
}

export async function getDoctorApi(): Promise<DoctorPayload> {
  const body = await apiJson<DoctorPayload>('/api/local/doctor', { label: 'Setup checks' });
  return {
    checks: Array.isArray(body?.checks) ? body.checks : [],
    generated_at: body?.generated_at || new Date().toISOString(),
  };
}

export async function getScannerRoleApi(): Promise<ScannerRolePayload> {
  return apiJson<ScannerRolePayload>('/api/local/scanner-role', { label: 'Scanner role helper' });
}

// -----------------------------------------------------------------------------
// REMEDIATION OUTPUT: PULL REQUEST, AWS CLI FIX
// -----------------------------------------------------------------------------

export async function openPullRequestApi(findingId: string, push = true): Promise<OpenPrResult> {
  const body = await apiJson<OpenPrResult>(`/api/approvals/${encodeURIComponent(findingId)}/open-pr`, {
    method: 'POST',
    body: { push },
    label: 'Open pull request',
  });
  if (body?.finding) upsertFindingInStore(body.finding);
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return body;
}

export async function getCliFixApi(findingId: string): Promise<CliFixResult> {
  const body = await apiJson<CliFixResult>(`/api/approvals/${encodeURIComponent(findingId)}/cli-fix`, {
    label: 'AWS CLI fix',
  });
  return {
    commands: Array.isArray(body?.commands) ? body.commands : [],
    notes: body?.notes || '',
    supported: Boolean(body?.supported),
  };
}

// -----------------------------------------------------------------------------
// MULTI-AGENT REMEDIATION WORKFLOWS
// -----------------------------------------------------------------------------

export async function listWorkflowRunsApi(): Promise<{
  runs: WorkflowRun[];
  workspace_id: string;
  is_simulated: boolean;
  ollama_policy_enabled?: boolean;
  workflow_hybrid_ready?: boolean;
  workflow_reasoning_model?: string | null;
}> {
  return apiJson('/api/workflows/runs', { label: 'Workflow runs' });
}

export async function getWorkflowRunApi(runId: string): Promise<WorkflowRun> {
  return apiJson<WorkflowRun>(`/api/workflows/runs/${encodeURIComponent(runId)}`, {
    label: 'Workflow run detail',
  });
}

export async function checkWorkflowGitHubBaseApi(runId: string) {
  return apiJson<{ base_branch: string; pinned_sha: string; remote_sha: string; matches: boolean }>(
    `/api/workflows/runs/${encodeURIComponent(runId)}/github-base`,
    { label: 'GitHub base check' },
  );
}

export async function getWorkflowEvidenceApi(runId: string, evidenceId: string): Promise<any> {
  return apiJson(`/api/workflows/runs/${encodeURIComponent(runId)}/evidence/${encodeURIComponent(evidenceId)}`, {
    label: 'Workflow evidence',
  });
}

export async function startWorkflowRunApi(payload: {
  finding_id: string;
  execution_profile?: 'rules_only' | 'ollama';
  idempotency_key?: string;
  async_mode?: boolean;
  step_delay_sec?: number;
}): Promise<{ success: boolean; created: boolean; run: WorkflowRun }> {
  return apiJson('/api/workflows/runs', {
    method: 'POST',
    body: payload,
    label: 'Start remediation workflow',
  });
}

export async function submitWorkflowOwnerDecisionApi(
  runId: string,
  payload: {
    expected_revision: number;
    decision: 'confirmed' | 'rejected' | 'disputed' | 'unknown';
    actor: string;
    role?: string;
    intended_access?: string;
    principal?: string | null;
    environment?: string;
    expiry_days?: number;
    rationale?: string;
    repair_input?: string;
    execution_profile?: 'rules_only' | 'ollama';
    idempotency_key?: string;
    async_mode?: boolean;
    step_delay_sec?: number;
  }
): Promise<{ success: boolean; run: WorkflowRun }> {
  return apiJson(`/api/workflows/runs/${encodeURIComponent(runId)}/owner-decision`, {
    method: 'POST',
    body: payload,
    label: 'Submit owner decision',
  });
}

export async function approveWorkflowReviewApi(
  runId: string,
  payload: {
    expected_revision: number;
    reviewer: string;
    reviewer_role: string;
    diff_hash: string;
    proposal_digest: string;
    destination_repo?: string;
    idempotency_key?: string;
  }
): Promise<{ success: boolean; run: WorkflowRun }> {
  const res = await apiJson<{ success: boolean; run: WorkflowRun }>(
    `/api/workflows/runs/${encodeURIComponent(runId)}/review-approve`,
    {
      method: 'POST',
      body: payload,
      label: 'Approve workflow review',
    }
  );
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return res;
}

export async function publishWorkflowDraftApi(
  runId: string,
  payload: {
    expected_revision: number;
    reviewer: string;
    reviewer_role: string;
    publish_mode: 'draft_pr' | 'local_branch' | 'patch_export';
    allowlisted_repo?: string;
    idempotency_key?: string;
  }
): Promise<{ success: boolean; run: WorkflowRun }> {
  const res = await apiJson<{ success: boolean; run: WorkflowRun }>(
    `/api/workflows/runs/${encodeURIComponent(runId)}/publish`,
    {
      method: 'POST',
      body: payload,
      label: 'Publish draft PR',
    }
  );
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return res;
}

export async function verifyWorkflowSourceApi(
  runId: string,
  payload: { expected_revision: number; repo_source?: string; subpath?: string; idempotency_key?: string }
): Promise<{ success: boolean; run: WorkflowRun }> {
  const res = await apiJson<{ success: boolean; run: WorkflowRun }>(
    `/api/workflows/runs/${encodeURIComponent(runId)}/verify-source`,
    {
      method: 'POST',
      body: payload,
      label: 'Verify PR branch source',
    }
  );
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return res;
}

export async function syncWorkflowPrApi(
  runId: string,
  payload?: { expected_revision?: number; repo_source?: string; subpath?: string }
): Promise<{ success: boolean; run: WorkflowRun; pr_status?: Record<string, any> }> {
  const res = await apiJson<{ success: boolean; run: WorkflowRun; pr_status?: Record<string, any> }>(
    `/api/workflows/runs/${encodeURIComponent(runId)}/sync-pr`,
    {
      method: 'POST',
      body: payload || {},
      label: 'Sync PR merge status',
    }
  );
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return res;
}

export async function verifyWorkflowDeploymentApi(
  runId: string,
  payload: {
    expected_revision: number;
    deployed_commit?: string;
    provider_read?: Record<string, boolean>;
    simulated?: boolean;
    actor?: string;
    idempotency_key?: string;
  }
): Promise<{ success: boolean; run: WorkflowRun }> {
  const res = await apiJson<{ success: boolean; run: WorkflowRun }>(
    `/api/workflows/runs/${encodeURIComponent(runId)}/verify-deployment`,
    {
      method: 'POST',
      body: payload,
      label: 'Verify deployment',
    }
  );
  useWorkspaceStore.getState().bumpWorkspaceRevision();
  return res;
}

export async function cancelWorkflowRunApi(
  runId: string,
  payload: { expected_revision: number; actor: string; reason?: string }
): Promise<{ success: boolean; run: WorkflowRun }> {
  return apiJson(`/api/workflows/runs/${encodeURIComponent(runId)}/cancel`, {
    method: 'POST',
    body: payload,
    label: 'Cancel workflow run',
  });
}

/** Copy text to the clipboard, falling back to a hidden textarea when the async API is blocked. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {}
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

/** Save text as a file in the browser (patch download). */
export function downloadText(filename: string, text: string, mime = 'text/x-diff'): void {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** "3 min ago" style relative time for scan timestamps. */
export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const sec = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (sec < 45) return 'just now';
  const min = Math.round(sec / 60);
  if (min < 60) return `${min} min ago`;
  const hr = Math.round(min / 60);
  if (hr < 24) return `${hr} h ago`;
  const d = Math.round(hr / 24);
  return `${d} d ago`;
}
