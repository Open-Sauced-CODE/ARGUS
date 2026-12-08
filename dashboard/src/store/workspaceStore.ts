import { create } from 'zustand';
import { DataSourceKind, HealthPayload, LastScanInfo, LocalStatusPayload, TenantInfo } from '../types';
import { useFindingsStore } from './findingsStore';

export type PersonaId = 'guest' | 'startup_ciso' | 'custom';

export interface UserPersona {
  id: PersonaId;
  name: string;
  title: string;
  org: string;
  initials: string;
  email: string;
}

/** Display personas. No real people: the sample company (SwasthyaPay) is fictional. */
export const PERSONAS: Record<'guest' | 'startup_ciso', UserPersona> = {
  guest: {
    id: 'guest',
    name: 'Guest',
    title: 'Exploring the sample workspace',
    org: 'SwasthyaPay (fictional sample company)',
    initials: 'GU',
    email: '',
  },
  startup_ciso: {
    id: 'startup_ciso',
    name: 'Security lead',
    title: 'Your workspace',
    org: 'Your organisation',
    initials: 'SL',
    email: '',
  },
};

/** True when this page was served by an ARGUS local agent (it embeds a per-launch session token). */
function servedByLocalAgent(): boolean {
  return typeof document !== 'undefined' && !!document.querySelector('meta[name="argus-token"]');
}

function detectInitialRuntimeTarget(): 'cloud' | 'local' {
  if (servedByLocalAgent()) return 'local';
  if (typeof window !== 'undefined') {
    const { hostname, port } = window.location;
    if ((hostname === '127.0.0.1' || hostname === 'localhost') && port === '8742') {
      return 'local';
    }
  }
  return 'cloud';
}

interface WorkspaceState {
  mode: 'sandbox' | 'startup';
  runtimeTarget: 'cloud' | 'local';
  workspaceRevision: number;
  localEngineUrl: string;
  localEngineDetected: boolean;
  localEngineChecking: boolean;
  localStatus: LocalStatusPayload | null;
  serverHealth: HealthPayload | null;
  persona: UserPersona;
  isOnboardingModalOpen: boolean;
  isTourOpen: boolean;
  tourDock: 'bottom-right' | 'bottom-left';
  tenant: TenantInfo;
  /** Where the most recent data call was answered from: the live API or the bundled fallback JSON. */
  dataOrigin: 'live' | 'fallback' | null;
  /** Last data-load error from the local engine (null after the next successful call). */
  dataError: string | null;
  /** Backend-declared provenance of the workspace data (contract §3). */
  dataSource: DataSourceKind | null;
  lastScan: LastScanInfo | null;
  /** Result of the latest /api/health poll (null = not checked yet). */
  healthOk: boolean | null;
  healthCheckedAt: number | null;

  setMode: (mode: 'sandbox' | 'startup') => void;
  setPersona: (personaId: PersonaId, custom?: Partial<UserPersona>) => void;
  setRuntimeTarget: (target: 'cloud' | 'local') => void;
  bumpWorkspaceRevision: () => void;
  setLocalEngineDetected: (detected: boolean, status?: LocalStatusPayload | null) => void;
  setLocalEngineChecking: (checking: boolean) => void;
  setServerHealth: (health: HealthPayload | null) => void;
  openOnboardingModal: () => void;
  closeOnboardingModal: () => void;
  openTour: () => void;
  closeTour: () => void;
  toggleTourDock: () => void;
  connectTenant: (tenantData: Partial<TenantInfo>, keepModalOpen?: boolean) => void;
  resetToSandbox: () => void;
  setDataOrigin: (origin: 'live' | 'fallback') => void;
  setDataError: (message: string | null) => void;
  setDataProvenance: (dataSource: DataSourceKind | null | undefined, lastScan: LastScanInfo | null | undefined) => void;
  setHealthCheck: (ok: boolean) => void;
}

// Fictional sample tenant shown on the public showcase (counts match the bundled sample graph).
const DEFAULT_STARTUP_TENANT: TenantInfo = {
  tenantId: 'tnt_in_9021',
  orgName: 'SwasthyaPay Technologies Pvt Ltd (sample)',
  awsAccountId: '987654321098',
  region: 'ap-south-1',
  iamRoleArn: 'arn:aws:iam::987654321098:role/argus-audit-role',
  externalId: 'argus-tnt-9021-mumbai',
  ollamaEndpoint: 'http://localhost:11434',
  status: 'ACTIVE',
  nodesDiscovered: 8,
  edgesDiscovered: 9,
  rulesEvaluated: 5,
  dpdpScore: 85, // mean of the sample's four scored rules (92, 74, 85, 88)
  connectedAt: '2026-11-21T11:45:00Z',
};

/** Leaving the showcase for a local agent: drop sample findings and provenance so nothing fictional lingers. */
function clearSampleWorkspace() {
  useFindingsStore.getState().clearFindings();
}

const initialTarget = detectInitialRuntimeTarget();

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  mode: initialTarget === 'local' ? 'startup' : 'sandbox',
  runtimeTarget: initialTarget,
  workspaceRevision: 0,
  localEngineUrl:
    servedByLocalAgent() && typeof window !== 'undefined' ? window.location.origin : 'http://127.0.0.1:8742',
  localEngineDetected: initialTarget === 'local',
  localEngineChecking: false,
  localStatus: null,
  serverHealth: null,
  persona: initialTarget === 'local' ? PERSONAS.startup_ciso : PERSONAS.guest,
  isOnboardingModalOpen: false,
  isTourOpen: false,
  tourDock: 'bottom-right',
  tenant: DEFAULT_STARTUP_TENANT,
  dataOrigin: null,
  dataError: null,
  dataSource: null,
  lastScan: null,
  healthOk: null,
  healthCheckedAt: null,

  setMode: (mode) =>
    set({
      mode,
      persona: mode === 'sandbox' ? PERSONAS.guest : PERSONAS.startup_ciso,
    }),

  setRuntimeTarget: (runtimeTarget) =>
    set((state) => {
      const switching = state.runtimeTarget !== runtimeTarget;
      if (switching && runtimeTarget === 'local') clearSampleWorkspace();
      if (switching && runtimeTarget === 'cloud') useFindingsStore.getState().resetFindings();
      return {
        runtimeTarget,
        workspaceRevision: state.workspaceRevision + 1,
        mode: runtimeTarget === 'local' ? 'startup' : state.mode,
        persona: runtimeTarget === 'local' ? PERSONAS.startup_ciso : state.persona,
        ...(switching ? { dataSource: null, lastScan: null, dataOrigin: null, dataError: null } : {}),
      };
    }),

  bumpWorkspaceRevision: () =>
    set((state) => ({ workspaceRevision: state.workspaceRevision + 1 })),

  setLocalEngineDetected: (localEngineDetected, localStatus = null) =>
    set((state) => ({
      localEngineDetected,
      localStatus: localStatus ?? state.localStatus,
    })),

  setLocalEngineChecking: (localEngineChecking) => set({ localEngineChecking }),

  setServerHealth: (serverHealth) =>
    set((state) => {
      if (!serverHealth) return { serverHealth };
      const isLocalBackend = serverHealth.runtime_mode === 'local_agent';
      const becameLocal = isLocalBackend && state.runtimeTarget !== 'local';
      if (becameLocal) clearSampleWorkspace();
      const localOrigin =
        isLocalBackend && typeof window !== 'undefined'
          ? window.location.origin
          : state.localEngineUrl;
      return {
        serverHealth,
        runtimeTarget: isLocalBackend ? 'local' : state.runtimeTarget,
        localEngineDetected: isLocalBackend ? true : state.localEngineDetected,
        localEngineUrl: localOrigin,
        mode: isLocalBackend ? 'startup' : state.mode,
        persona: isLocalBackend ? PERSONAS.startup_ciso : state.persona,
        ...(becameLocal
          ? { dataSource: null, lastScan: null, dataOrigin: null, workspaceRevision: state.workspaceRevision + 1 }
          : {}),
      };
    }),

  setPersona: (personaId, custom) =>
    set(() => {
      if (personaId === 'guest') {
        return { persona: PERSONAS.guest, mode: 'sandbox' };
      }
      if (personaId === 'startup_ciso') {
        return { persona: PERSONAS.startup_ciso, mode: 'startup' };
      }
      return {
        persona: {
          id: 'custom',
          name: custom?.name || 'Security lead',
          title: custom?.title || 'Your workspace',
          org: custom?.org || 'Your organisation',
          initials: custom?.initials || 'SL',
          email: custom?.email || '',
        },
        mode: 'startup',
      };
    }),

  openOnboardingModal: () => set({ isOnboardingModalOpen: true }),
  closeOnboardingModal: () => set({ isOnboardingModalOpen: false }),

  openTour: () => set({ isTourOpen: true }),
  closeTour: () => set({ isTourOpen: false }),
  toggleTourDock: () =>
    set((state) => ({
      tourDock: state.tourDock === 'bottom-right' ? 'bottom-left' : 'bottom-right',
    })),

  connectTenant: (tenantData, keepModalOpen = false) =>
    set((state) => ({
      mode: 'startup',
      persona: {
        ...PERSONAS.startup_ciso,
        org: tenantData.orgName || state.tenant.orgName,
      },
      isOnboardingModalOpen: keepModalOpen ? state.isOnboardingModalOpen : false,
      tenant: {
        ...state.tenant,
        ...tenantData,
        status: 'ACTIVE',
        connectedAt: new Date().toISOString(),
      },
    })),

  resetToSandbox: () =>
    set((state) => {
      if (state.runtimeTarget !== 'cloud') useFindingsStore.getState().resetFindings();
      return {
        mode: 'sandbox',
        runtimeTarget: 'cloud',
        workspaceRevision: state.workspaceRevision + 1,
        persona: PERSONAS.guest,
        dataSource: null,
        lastScan: null,
        dataError: null,
      };
    }),

  setDataOrigin: (dataOrigin) =>
    set((state) => (state.dataOrigin === dataOrigin ? state : { dataOrigin })),

  setDataError: (dataError) => set((state) => (state.dataError === dataError ? state : { dataError })),

  setDataProvenance: (dataSource, lastScan) =>
    set((state) => ({
      dataSource: dataSource === undefined ? state.dataSource : dataSource,
      lastScan: lastScan === undefined ? state.lastScan : lastScan,
    })),

  setHealthCheck: (healthOk) => set({ healthOk, healthCheckedAt: Date.now() }),
}));

/** True when this page is being served by the ARGUS local agent itself (same origin, token embedded). */
export function isServedByLocalAgent(): boolean {
  const { serverHealth } = useWorkspaceStore.getState();
  if (serverHealth?.runtime_mode === 'local_agent') return true;
  if (typeof document !== 'undefined') {
    const meta = document.querySelector<HTMLMetaElement>('meta[name="argus-token"]');
    if (meta?.content) return true;
  }
  return false;
}

/**
 * Switch the dashboard to the local engine. When this page is the public portal, the
 * browser navigates to the local agent (which serves this same UI with its session token)
 * instead of issuing cross-origin API calls the local agent would reject.
 */
export function switchToLocalEngine(): void {
  const state = useWorkspaceStore.getState();
  if (isServedByLocalAgent()) {
    state.setRuntimeTarget('local');
    return;
  }
  if (typeof window !== 'undefined') {
    const target = (state.localEngineUrl || 'http://127.0.0.1:8742').replace(/\/+$/, '');
    window.location.href = `${target}/`;
  }
}

