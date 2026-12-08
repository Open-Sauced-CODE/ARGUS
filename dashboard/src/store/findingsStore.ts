import { create } from 'zustand';
import { iamFindings } from '../types';
import rawFindings from '../mock/mockFindings.json';

interface FindingsState {
  findings: iamFindings[];
  /** Offline sample only: records the decision in this browser. The finding stays open. */
  approveFinding: (id: string) => { success: boolean; finding?: iamFindings };
  /** Back to the bundled (fictional) sample findings: showcase only. */
  resetFindings: () => void;
  /** Empty the store: used when the dashboard talks to a local agent. */
  clearFindings: () => void;
  getPendingFindings: () => iamFindings[];
  getAppliedFindings: () => iamFindings[];
  getPendingCount: () => number;
}

const sampleFindings = (): iamFindings[] => JSON.parse(JSON.stringify(rawFindings));

/** A page served by a local agent (token meta tag, or the agent's default port) never starts with sample data. */
function startsLocal(): boolean {
  if (typeof document !== 'undefined' && document.querySelector('meta[name="argus-token"]')) return true;
  if (typeof window !== 'undefined') {
    const { hostname, port } = window.location;
    if ((hostname === '127.0.0.1' || hostname === 'localhost') && port === '8742') return true;
  }
  return false;
}

export const useFindingsStore = create<FindingsState>((set, get) => ({
  findings: startsLocal() ? [] : sampleFindings(),

  approveFinding: (id: string) => {
    let updatedItem: iamFindings | undefined;
    set((state) => {
      const next = state.findings.map((item) => {
        if (item.finding_id === id) {
          updatedItem = {
            ...item,
            auto_apply_status: 'APPROVED',
            status: 'APPROVED',
            approved_at: new Date().toISOString(),
            lifecycle: {
              state: 'open',
              label: 'Approved, awaiting verification',
              verification: {
                gate: item.lifecycle?.verification.gate ?? 'not_run',
                patch: item.lifecycle?.verification.patch ?? 'not_exported',
                rescan: 'pending',
              },
            },
          };
          return updatedItem;
        }
        return item;
      });
      return { findings: next };
    });

    return {
      success: !!updatedItem,
      finding: updatedItem,
    };
  },

  resetFindings: () => {
    set({ findings: sampleFindings() });
  },

  clearFindings: () => {
    set({ findings: [] });
  },

  getPendingFindings: () => {
    return get().findings.filter(
      (f) => f.auto_apply_status === 'NEEDS_APPROVAL' || f.auto_apply_status === 'ESCALATED'
    );
  },

  getAppliedFindings: () => {
    return get().findings.filter(
      (f) => f.auto_apply_status === 'APPROVED' || f.auto_apply_status === 'APPLIED'
    );
  },

  getPendingCount: () => {
    return get().findings.filter(
      (f) => f.auto_apply_status === 'NEEDS_APPROVAL' || f.auto_apply_status === 'ESCALATED'
    ).length;
  },
}));
