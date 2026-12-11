import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useLiveData } from '../hooks/useLiveData';
import { LocalDataNotice } from '../components/common/LocalDataNotice';
import { Link, useSearchParams } from 'react-router-dom';
import { getInitialGraph, getInitialInterdiction, getInterdiction, getGraph, getLocalStatus, isLocalBackend } from '../api';
import { iamNodes, iamEdges, iamRem, NodeKind, EdgeType, GraphPayload } from '../types';
import { useBudgetStore } from '../store/budgetStore';
import { useWorkspaceStore } from '../store/workspaceStore';
import { AttackGraphCanvas } from '../components/graph/AttackGraphCanvas';
import { FilterSidebar } from '../components/map/FilterSidebar';
import { NodeDetailPanel } from '../components/map/NodeDetailPanel';
import { ChevronRight, GitFork, List, Network, SlidersHorizontal } from 'lucide-react';

// ---- Multi-source/multi-target shortest path via BFS through directed edges ----
function bfsShortestPathMany(
  edges: iamEdges[],
  fromIds: string[],
  toIds: Set<string>
): Set<string> | null {
  if (!fromIds.length || toIds.size === 0) return null;
  for (const s of fromIds) {
    if (toIds.has(s)) return new Set([s]);
  }

  const adj = new Map<string, string[]>();
  edges.forEach((e) => {
    if (!adj.has(e.source)) adj.set(e.source, []);
    adj.get(e.source)!.push(e.target);
  });

  const visited = new Set<string>(fromIds);
  const prev = new Map<string, string>();
  const queue: string[] = [...fromIds];

  while (queue.length > 0) {
    const cur = queue.shift()!;
    const neighbors = adj.get(cur) ?? [];
    for (const nb of neighbors) {
      if (!visited.has(nb)) {
        visited.add(nb);
        prev.set(nb, cur);
        if (toIds.has(nb)) {
          const path = new Set<string>();
          let c: string | undefined = nb;
          while (c !== undefined) {
            path.add(c);
            c = prev.get(c);
          }
          return path;
        }
        queue.push(nb);
      }
    }
  }
  return null;
}

// ---- Stats bar above the canvas ----
interface StatsBarProps {
  nodes: iamNodes[];
  edges: iamEdges[];
  interdiction: iamRem;
  shortestPathLength: number | null;
}
const StatsBar: React.FC<StatsBarProps> = ({ nodes, edges, interdiction, shortestPathLength }) => {
  const attackNodes = useMemo(() => {
    const attackEdges = edges.filter((e) => e.isAttackPath);
    const ids = new Set<string>();
    attackEdges.forEach((e) => { ids.add(e.source); ids.add(e.target); });
    return ids.size;
  }, [edges]);

  const interdictedEdgeCount = edges.filter((e) => e.isInterdicted).length;

  return (
    <div className="graph-stats" aria-label="Graph statistics">
      <span><b>{nodes.length}</b> nodes <span aria-hidden="true">·</span> <b>{edges.length}</b> relationships</span>
      <span><i className="graph-legend-line attack" /> <b>{attackNodes}</b> nodes on attack paths</span>
      <span><b>{interdictedEdgeCount}</b> interdicted</span>
      <span>Modeled residual exposure <b>{(interdiction.residual_likelihood * 100).toFixed(1)}%</b> <span>(K={interdiction.budget})</span></span>
      {shortestPathLength !== null && <span><b>{shortestPathLength}</b> shortest-path hops</span>}
    </div>
  );
};

// ============================================================
export const MapPage: React.FC = () => {
  // Shared budget K & workspace state
  const { k } = useBudgetStore();
  const { runtimeTarget, workspaceRevision, serverHealth } = useWorkspaceStore();
  const canMarkNodes = runtimeTarget === 'local' && serverHealth?.runtime_mode === 'local_agent';

  // Data: empty against the local engine until it answers (the fictional sample on the showcase).
  // A failed refresh keeps the last loaded graph; the notice says which scan it came from.
  const graphLive = useLiveData<GraphPayload>(
    async () => {
      const g = await getGraph();
      return g && Array.isArray(g.nodes) ? g : getInitialGraph();
    },
    [runtimeTarget, workspaceRevision],
    () => getInitialGraph()
  );
  const interLive = useLiveData<iamRem>(() => getInterdiction(k), [k, runtimeTarget, workspaceRevision], () =>
    getInitialInterdiction(k)
  );
  const graphData = graphLive.data;
  const interdiction = interLive.data;
  const loadError = graphLive.error || interLive.error;

  const allNodes: iamNodes[] = graphData.nodes as iamNodes[];

  // Update edges dynamically to mark interdicted cuts according to shared K
  const allEdges: iamEdges[] = useMemo(() => {
    const cutSet = new Set(
      (interdiction.edges_interdicted || []).map((e) => `${e.source}->${e.target}`)
    );
    return (graphData.edges as iamEdges[]).map((e) => {
      const isCut = cutSet.has(`${e.source}->${e.target}`);
      return {
        ...e,
        isInterdicted: isCut,
      };
    });
  }, [graphData.edges, interdiction.edges_interdicted]);

  // Derive all distinct kinds and etypes from data
  const allKinds = useMemo<NodeKind[]>(() => {
    const kinds = new Set<NodeKind>();
    allNodes.forEach((n) => kinds.add(n.kind));
    return Array.from(kinds);
  }, [allNodes]);

  const allEtypes = useMemo<EdgeType[]>(() => {
    const etypes = new Set<EdgeType>();
    allEdges.forEach((e) => etypes.add(e.etype));
    return Array.from(etypes);
  }, [allEdges]);

  // Filter state
  const [visibleKinds, setVisibleKinds] = useState<Set<NodeKind>>(() => new Set(allKinds));
  const [visibleEtypes, setVisibleEtypes] = useState<Set<EdgeType>>(() => new Set(allEtypes));
  const [showAttackPath, setShowAttackPath] = useState(true);
  const [showResidual, setShowResidual] = useState(true);

  // Keep filter sets in sync when allKinds/allEtypes change
  useEffect(() => { setVisibleKinds(new Set(allKinds)); }, [allKinds]);
  useEffect(() => { setVisibleEtypes(new Set(allEtypes)); }, [allEtypes]);

  // Selection state with searchParams
  const [searchParams, setSearchParams] = useSearchParams();
  const initialParam = searchParams.get('node');
  const pinnedRev = searchParams.get('pinned_rev');
  const [selectedId, setSelectedId] = useState<string | null>(initialParam);

  useEffect(() => {
    const param = searchParams.get('node');
    if (param && param !== selectedId) {
      setSelectedId(param);
    }
  }, [searchParams, selectedId]);

  const [liveRev, setLiveRev] = useState('');
  useEffect(() => {
    if (!pinnedRev || !isLocalBackend()) return;
    let alive = true;
    getLocalStatus()
      .then((s) => {
        if (alive) setLiveRev(s?.last_scan?.commit || s?.last_scan?.scan_id || '');
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [pinnedRev, workspaceRevision]);
  const pinnedRevMismatch = Boolean(
    pinnedRev && liveRev && pinnedRev !== liveRev && !pinnedRev.startsWith(liveRev)
  );

  const selectedNode = useMemo(
    () => allNodes.find((n) => n.id === selectedId) ?? null,
    [allNodes, selectedId]
  );

  // Shortest-path highlight: across all entry points → any crown jewel (or to/from selected node)
  const entryIds = useMemo(() => allNodes.filter((n) => n.isEntry).map((n) => n.id), [allNodes]);
  const crownIds = useMemo(() => new Set(allNodes.filter((n) => n.isCrownJewel).map((n) => n.id)), [allNodes]);

  const [shortestPathHighlight, setShortestPathHighlight] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [showRelationships, setShowRelationships] = useState(false);
  const visibleEdges = useMemo(() => {
    const nodeIds = new Set(allNodes.filter(node => visibleKinds.has(node.kind)).map(node => node.id));
    return allEdges.filter(edge =>
      nodeIds.has(edge.source) && nodeIds.has(edge.target) &&
      visibleEtypes.has(edge.etype) && (showAttackPath || !edge.isAttackPath) &&
      (showResidual || !edge.residual));
  }, [allNodes, allEdges, visibleKinds, visibleEtypes, showAttackPath, showResidual]);
  const nodeLabels = new Map(allNodes.map(node => [node.id, node.label]));
  const activeFilters = allKinds.length - visibleKinds.size + allEtypes.length - visibleEtypes.size +
    Number(!showAttackPath) + Number(!showResidual);

  const highlightNodeIds = useMemo<Set<string> | undefined>(() => {
    if (!shortestPathHighlight || crownIds.size === 0) return undefined;
    if (selectedId && !crownIds.has(selectedId)) {
      const fromSel = bfsShortestPathMany(visibleEdges, [selectedId], crownIds);
      if (fromSel) return fromSel;
    }
    if (selectedId && crownIds.has(selectedId) && entryIds.length) {
      const toSel = bfsShortestPathMany(visibleEdges, entryIds, new Set([selectedId]));
      if (toSel) return toSel;
    }
    const fromEntries = bfsShortestPathMany(visibleEdges, entryIds, crownIds);
    if (fromEntries) return fromEntries;
    const attackSources = Array.from(new Set(visibleEdges.filter((e) => e.isAttackPath).map((e) => e.source)));
    return bfsShortestPathMany(visibleEdges, attackSources, crownIds) ?? undefined;
  }, [shortestPathHighlight, selectedId, entryIds, crownIds, visibleEdges]);

  const shortestPathLength = highlightNodeIds ? highlightNodeIds.size - 1 : null;

  // Handlers
  const handleToggleKind = useCallback((kind: NodeKind) => {
    setVisibleKinds((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  }, []);

  const handleToggleEtype = useCallback((etype: EdgeType) => {
    setVisibleEtypes((prev) => {
      const next = new Set(prev);
      if (next.has(etype)) next.delete(etype);
      else next.add(etype);
      return next;
    });
  }, []);

  const handleResetFilters = useCallback(() => {
    setVisibleKinds(new Set(allKinds));
    setVisibleEtypes(new Set(allEtypes));
    setShowAttackPath(true);
    setShowResidual(true);
  }, [allKinds, allEtypes]);

  const handleSelect = useCallback((id: string | null) => {
    setSelectedId(id);
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (id) {
          next.set('node', id);
        } else {
          next.delete('node');
        }
        return next;
      },
      { replace: true }
    );
  }, [setSearchParams]);

  return (
    <div className="board graph-explorer">
      <div className="crumb"><Link to="/">Workspace</Link><ChevronRight /> Attack Map</div>
      <div className="board-heading">
        <div>
          <h1>Attack Map</h1>
          <p className="board-sub">Trace modeled relationships from entry points to protected assets.</p>
        </div>
      </div>

      {pinnedRev && (
        <div
          role="status"
          className={`p-3 rounded-panel border text-[13px] flex flex-wrap items-center justify-between gap-2 ${
            pinnedRevMismatch
              ? 'bg-saffron/15 border-saffron/40 text-ink'
              : 'bg-paper border-peacock/40 text-ink'
          }`}
        >
          <span>
            {pinnedRevMismatch ? (
              <>
                Workflow pinned to scan revision <code className="font-mono">{pinnedRev.slice(0, 12)}</code>, but live graph is at{' '}
                <code className="font-mono">{liveRev.slice(0, 12)}</code>. Relationships shown reflect the current workspace scan.
              </>
            ) : (
              <>
                Showing modeled graph relationships for workflow pinned revision{' '}
                <code className="font-mono">{pinnedRev.slice(0, 12)}</code>.
              </>
            )}
          </span>
          <Link to="/workflows" className="text-peacock font-medium hover:underline">
            Back to Workflows
          </Link>
        </div>
      )}

      {isLocalBackend() && (loadError || !allNodes.length || !graphLive.loaded) && (
        <LocalDataNotice
          loading={graphLive.loading || interLive.loading}
          loaded={graphLive.loaded}
          error={loadError}
          onRetry={() => { graphLive.reload(); interLive.reload(); }}
          subject="attack paths"
        />
      )}

      <section className="workspace-panel graph-workspace" aria-label="Attack path visualization">
        <div className="panel-heading graph-toolbar">
          <span><Network size={17}/> Attack path visualization</span>
          <div className="graph-actions">
            <button className="console-btn" type="button" aria-expanded={filtersOpen}
              aria-controls="graph-filter-panel" onClick={() => setFiltersOpen(open => !open)}>
              <SlidersHorizontal size={15}/> Filters {activeFilters > 0 && <b>{activeFilters}</b>}
            </button>
            <button className="console-btn" type="button" aria-pressed={shortestPathHighlight}
              title="Highlight the shortest modeled path, including relationships marked for interdiction"
              onClick={() => setShortestPathHighlight(active => !active)}>
              <GitFork size={15}/> Shortest path
            </button>
            <button className="console-btn" type="button" aria-pressed={showRelationships}
              onClick={() => setShowRelationships(active => !active)}>
              {showRelationships ? <Network size={15}/> : <List size={15}/>}
              {showRelationships ? 'Graph' : 'Relationships'}
            </button>
          </div>
        </div>
        <StatsBar nodes={allNodes} edges={allEdges} interdiction={interdiction}
          shortestPathLength={shortestPathLength}/>
        {shortestPathHighlight && !highlightNodeIds && (
          <p className="graph-status" role="status">No modeled path to a crown jewel under these filters.</p>
        )}
        <div className="graph-workspace-body">
          {filtersOpen && (
            <FilterSidebar
              allKinds={allKinds} allEtypes={allEtypes}
              visibleKinds={visibleKinds} visibleEtypes={visibleEtypes}
              showAttackPath={showAttackPath} showResidual={showResidual}
              onToggleKind={handleToggleKind} onToggleEtype={handleToggleEtype}
              onToggleAttackPath={() => setShowAttackPath(v => !v)}
              onToggleResidual={() => setShowResidual(v => !v)}
              onReset={handleResetFilters}
            />
          )}
          <div className="graph-viewport">
            {showRelationships ? (
              <div className="board-table-wrap graph-relationship-list">
                <table className="board-table">
                  <thead><tr><th>Source</th><th>Relationship</th><th>Target</th><th>Path status</th></tr></thead>
                  <tbody>{visibleEdges.map((edge, index) => (
                    <tr key={index}>
                      <td><button className="resource-name" onClick={() => handleSelect(edge.source)}>{nodeLabels.get(edge.source)}</button></td>
                      <td>{edge.etype.toLowerCase().replace(/_/g, ' ')}</td>
                      <td><button className="resource-name" onClick={() => handleSelect(edge.target)}>{nodeLabels.get(edge.target)}</button></td>
                      <td>{edge.isInterdicted ? 'Interdicted' : edge.isAttackPath ? 'Attack path' : edge.residual ? 'Residual path' : 'Modeled'}</td>
                    </tr>
                  ))}</tbody>
                </table>
                {!visibleEdges.length && <p className="empty-note">No relationships in this view.</p>}
              </div>
            ) : (
              <AttackGraphCanvas
                nodes={allNodes} edges={allEdges} interdiction={interdiction}
                selectedId={selectedId} onSelect={handleSelect} compact={false}
                visibleKinds={visibleKinds} visibleEtypes={visibleEtypes}
                showAttackPath={showAttackPath} showResidual={showResidual}
                highlightNodeIds={highlightNodeIds}
              />
            )}
          </div>
          {selectedNode && (
            <NodeDetailPanel node={selectedNode} allEdges={allEdges} allNodes={allNodes}
              onClose={() => handleSelect(null)} onSelectNode={handleSelect} localMode={canMarkNodes}/>
          )}
        </div>
      </section>
    </div>
  );
};
