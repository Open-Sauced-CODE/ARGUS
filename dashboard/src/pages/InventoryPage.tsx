import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { AlertCircle, AlertTriangle, Boxes, RefreshCw, Search, Cloud, ChevronRight, X } from 'lucide-react';

import { getInventoryApi, getInitialGraph, timeAgo } from '../api';
import { InventoryPayload, InventoryRow } from '../types';
import { useWorkspaceStore } from '../store/workspaceStore';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';
import { CoverageTable } from '../components/scan/CoverageTable';

const SOURCE_LABELS: Record<string, string> = { iac: 'Terraform', live: 'Live AWS', sample: 'Sample graph' };

function distinct(rows: InventoryRow[], key: (r: InventoryRow) => string | null | undefined): string[] {
  const set = new Set<string>();
  rows.forEach((r) => {
    const v = key(r);
    if (v) set.add(v);
  });
  return Array.from(set).sort();
}

export const InventoryPage: React.FC = () => {
  const [selected, setSelected] = useState<InventoryRow | null>(null);
  const drawer = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (selected) drawer.current?.showModal();
  }, [selected]);
  const { runtimeTarget, serverHealth, workspaceRevision, openOnboardingModal } = useWorkspaceStore();
  const isLocalAgent = runtimeTarget === 'local' && serverHealth?.runtime_mode === 'local_agent';

  const [data, setData] = useState<InventoryPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [searchParams] = useSearchParams();
  const pinnedRev = searchParams.get('pinned_rev');
  const urlQuery = searchParams.get('q') || '';
  const [query, setQuery] = useState(urlQuery);
  useEffect(() => {
    if (urlQuery) setQuery(urlQuery);
  }, [urlQuery]);
  const [typeFilter, setTypeFilter] = useState('');
  const [accountFilter, setAccountFilter] = useState('');
  const [regionFilter, setRegionFilter] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');
  const [roleFilter, setRoleFilter] = useState<'' | 'entry' | 'crown' | 'findings'>('');

  const load = async () => {
    if (!isLocalAgent) return;
    setLoading(true);
    setError(null);
    try {
      setData(await getInventoryApi());
    } catch (err: any) {
      setError(err?.message || 'Could not load the inventory.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [isLocalAgent, workspaceRevision]);

  const showcase = runtimeTarget === 'cloud' && serverHealth?.runtime_mode !== 'local_agent';
  const sampleRows = useMemo<InventoryRow[]>(() => showcase ? getInitialGraph().nodes.map(n => ({
    resource_id:n.id, name:n.label, type:n.kind, source:'sample', node_id:n.id, kind:n.kind,
    account_id:null, region:null, tags:{}, data_class:null, source_file:null, address:null,
    is_entry:Boolean(n.isEntry), is_crown_jewel:Boolean(n.isCrownJewel), findings_count:0, risk:n.risk,
  })) : [], [showcase]);
  const rows = showcase ? sampleRows : data?.rows || [];
  const types = useMemo(() => distinct(rows, (r) => r.type), [rows]);
  const accounts = useMemo(() => distinct(rows, (r) => r.account_id), [rows]);
  const regions = useMemo(() => distinct(rows, (r) => r.region), [rows]);
  const sources = useMemo(() => distinct(rows, (r) => r.source), [rows]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rows.filter((r) => {
      if (typeFilter && r.type !== typeFilter) return false;
      if (accountFilter && r.account_id !== accountFilter) return false;
      if (regionFilter && r.region !== regionFilter) return false;
      if (sourceFilter && r.source !== sourceFilter) return false;
      if (roleFilter === 'entry' && !r.is_entry) return false;
      if (roleFilter === 'crown' && !r.is_crown_jewel) return false;
      if (roleFilter === 'findings' && !(r.findings_count > 0)) return false;
      if (!q) return true;
      const hay = [
        r.name,
        r.resource_id,
        r.type,
        r.account_id,
        r.region,
        r.address,
        r.source_file,
        r.data_class,
        ...Object.entries(r.tags || {}).map(([k, v]) => `${k}=${v}`),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [rows, query, typeFilter, accountFilter, regionFilter, sourceFilter, roleFilter]);

  const entryCount = rows.filter((r) => r.is_entry).length;
  const crownCount = rows.filter((r) => r.is_crown_jewel).length;
  const withFindings = rows.filter((r) => r.findings_count > 0).length;
  const lastScan = data?.last_scan;

  const resetFilters = () => {
    setQuery('');
    setTypeFilter('');
    setAccountFilter('');
    setRegionFilter('');
    setSourceFilter('');
    setRoleFilter('');
  };

  const selectClass = 'px-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs text-ink min-w-0';

  return (
    <div className="board inventory-board">
      <div className="crumb">Workspace <ChevronRight/> Inventory</div>
      <div className="board-heading"><div><h1>Resource inventory</h1>
      <p className="board-sub">{showcase ? 'Sample graph entities · Fictional showcase inventory' : lastScan ? 'Local inventory · '+lastScan.target : 'Your local scan inventory'}</p></div>
      <Link className="console-btn" to="/connections">Connections <ChevronRight size={15}/></Link></div>
      {pinnedRev && (
        <div
          role="status"
          className={`p-3 rounded-panel border text-[13px] flex flex-wrap items-center justify-between gap-2 ${
            lastScan?.commit && pinnedRev !== lastScan.commit && !pinnedRev.startsWith(lastScan.commit)
              ? 'bg-saffron/15 border-saffron/40 text-ink'
              : 'bg-paper border-peacock/40 text-ink'
          }`}
        >
          <span>
            {lastScan?.commit && pinnedRev !== lastScan.commit && !pinnedRev.startsWith(lastScan.commit) ? (
              <>
                Workflow pinned to source revision <code className="font-mono">{pinnedRev.slice(0, 12)}</code>; live inventory reflects{' '}
                <code className="font-mono">{lastScan.commit.slice(0, 12)}</code>.
              </>
            ) : (
              <>
                Filtered from workflow pinned at source revision <code className="font-mono">{pinnedRev.slice(0, 12)}</code>.
              </>
            )}
          </span>
          <Link to="/workflows" className="text-peacock font-medium hover:underline">
            Back to Workflows
          </Link>
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="p-4 bg-paper rounded-panel border border-garnet/40 text-garnet flex items-center justify-between gap-3"
        >
          <div className="flex items-start gap-2 text-[14px]">
            <AlertCircle className="w-4 h-4 flex-shrink-0 mt-0.5" />
            <div className="space-y-0.5">
              <span>{error}</span>
              {data && lastScan && (
                <p className="text-[12px] text-ink">
                  Showing the inventory from the scan taken {new Date(lastScan.scanned_at).toLocaleString()} (
                  {timeAgo(lastScan.scanned_at)}). It may be out of date.
                </p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={load}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control bg-peacock text-paper text-[12px] font-medium flex-shrink-0"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Try again</span>
          </button>
        </div>
      )}
      {loading && !data ? (
        <div className="space-y-4 animate-pulse">
          <div className="h-20 bg-ink-border/30 rounded-panel" />
          <div className="h-64 bg-ink-border/30 rounded-panel" />
        </div>
      ) : rows.length === 0 ? (
        <section className="border-y border-ink-border py-10 flex flex-col items-center text-center gap-3">
          <Boxes className="w-8 h-8 text-ink-faint" strokeWidth={1.5} />
          <p className="text-[14px] text-ink-muted max-w-md">
            The inventory is empty. Start a scan and every resource ARGUS reads appears here with its role in the attack graph.
          </p>
          <button
            type="button"
            onClick={openOnboardingModal}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-control bg-peacock text-paper font-medium text-[13.5px] hover:bg-peacock-hover transition-colors shadow-sm"
          >
            <Cloud className="w-4 h-4" />
            <span>Start a scan</span>
          </button>
        </section>
      ) : (
        <>
          {/* Summary counts */}
          <section
            aria-label="Inventory summary"
            className="grid grid-cols-3 md:grid-cols-6 divide-x divide-ink-border border-y border-ink-border py-4"
          >
            {[
              { label: 'Resources', value: rows.length },
              { label: 'Types', value: types.length },
              { label: 'Accounts', value: accounts.length || '—' },
              { label: 'Regions', value: regions.length || '—' },
              { label: 'Entry points', value: entryCount, onClick: () => setRoleFilter('entry') },
              { label: 'Crown jewels', value: crownCount, onClick: () => setRoleFilter('crown') },
            ].map((stat) => (
              <button
                key={stat.label}
                type="button"
                onClick={stat.onClick}
                disabled={!stat.onClick}
                className="px-4 py-1 text-left disabled:cursor-default group"
              >
                <p className="text-[12px] uppercase font-mono text-ink-faint">{stat.label}</p>
                <p className={`font-headline text-2xl text-ink tabular-nums ${stat.onClick ? 'group-hover:text-peacock' : ''}`}>
                  {stat.value}
                </p>
              </button>
            ))}
          </section>

          {data?.warnings && data.warnings.length > 0 && (
            <div className="p-3 bg-saffron/10 border border-saffron/30 rounded-control space-y-1 text-[12.5px] text-ink">
              {data.warnings.map((w, i) => (
                <div key={i} className="flex items-start gap-2">
                  <AlertTriangle className="w-3.5 h-3.5 text-saffron-dark flex-shrink-0 mt-0.5" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          <div className="inventory-breakdown">
            {[{label:'Resource types', values:types.map(type=>({label:type,count:rows.filter(r=>r.type===type).length,select:()=>setTypeFilter(type)}))},
              {label:'Graph roles',values:[{label:'Entry points',count:entryCount,select:()=>setRoleFilter('entry')},{label:'Crown jewels',count:crownCount,select:()=>setRoleFilter('crown')}]},
              {label:'Evidence sources',values:sources.map(source=>({label:SOURCE_LABELS[source] || source,count:rows.filter(r=>r.source===source).length,select:()=>setSourceFilter(source)}))}].map(group=><section key={group.label} className="workspace-panel"><div className="panel-heading"><span>{group.label}</span></div><div className="breakdown-list">{group.values.sort((a,b)=>b.count-a.count).map(v=><button key={v.label} onClick={v.select}><span>{v.label}</span><b>{v.count}</b></button>)}</div></section>)}
          </div>
          {/* Filters */}
          <section className="flex flex-wrap items-center gap-2" aria-label="Inventory filters">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="w-3.5 h-3.5 text-ink-faint absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search name, ARN, address, tag..."
                className="w-full pl-8 pr-2.5 py-1.5 bg-paper border border-ink-border rounded-control text-xs"
              />
            </div>
            <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} className={selectClass} aria-label="Type">
              <option value="">All types</option>
              {types.map((t) => (
                <option key={t} value={t}>
                  {t} ({data?.summary.by_type?.[t] ?? rows.filter((r) => r.type === t).length})
                </option>
              ))}
            </select>
            <select value={accountFilter} onChange={(e) => setAccountFilter(e.target.value)} className={selectClass} aria-label="Account">
              <option value="">All accounts</option>
              {accounts.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
            <select value={regionFilter} onChange={(e) => setRegionFilter(e.target.value)} className={selectClass} aria-label="Region">
              <option value="">All regions</option>
              {regions.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
            <select value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value)} className={selectClass} aria-label="Source">
              <option value="">All sources</option>
              {sources.map((s) => (
                <option key={s} value={s}>
                  {SOURCE_LABELS[s] || s}
                </option>
              ))}
            </select>
            <select
              value={roleFilter}
              onChange={(e) => setRoleFilter(e.target.value as typeof roleFilter)}
              className={selectClass}
              aria-label="Role"
            >
              <option value="">Any role</option>
              <option value="entry">Entry points</option>
              <option value="crown">Crown jewels</option>
              {!showcase && <option value="findings">With findings ({withFindings})</option>}
            </select>
            <button
              type="button"
              onClick={resetFilters}
              className="px-2.5 py-1.5 text-xs font-medium text-ink-muted hover:text-ink"
            >
              Reset
            </button>
          </section>

          {/* Table */}
          <section aria-label="Resources" className="overflow-x-auto">
            <table className="w-full text-left">
              <thead>
                <tr className="text-[12px] text-ink-faint border-b border-ink-border">
                  <th className="py-2 pr-3 font-normal">Resource</th>
                  <th className="py-2 pr-3 font-normal">Type</th>
                  <th className="py-2 pr-3 font-normal">Account</th>
                  <th className="py-2 pr-3 font-normal">Region</th>
                  <th className="py-2 pr-3 font-normal">Source</th>
                  <th className="py-2 pr-3 font-normal">Role</th>
                  <th className="py-2 font-normal text-right">Findings</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink-border/50">
                {filtered.map((r) => (
                  <tr key={`${r.source}:${r.resource_id}`} className="align-top hover:bg-ink-border/20 transition-colors">
                    <td className="py-2.5 pr-3 max-w-[320px]">
                      <button className="resource-name" onClick={()=>setSelected(r)}>{r.name || r.resource_id}</button>
                      <p className="font-mono text-[11px] text-ink-muted truncate" title={r.resource_id}>
                        {r.address || r.resource_id}
                      </p>
                      {r.data_class && (
                        <p className="text-[11px] text-ink-muted mt-0.5">
                          Data class: <span className="font-mono text-ink">{r.data_class}</span>
                        </p>
                      )}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-[12px] text-ink-muted whitespace-nowrap">{r.type}</td>
                    <td className="py-2.5 pr-3 font-mono text-[12px] text-ink-muted whitespace-nowrap">{r.account_id || '—'}</td>
                    <td className="py-2.5 pr-3 font-mono text-[12px] text-ink-muted whitespace-nowrap">{r.region || '—'}</td>
                    <td className="py-2.5 pr-3 text-[12.5px] text-ink whitespace-nowrap">
                      {SOURCE_LABELS[r.source] || r.source}
                      {r.source_file && (
                        <p className="font-mono text-[10.5px] text-ink-faint truncate max-w-[160px]" title={r.source_file}>
                          {r.source_file.split(/[\\/]/).pop()}
                        </p>
                      )}
                    </td>
                    <td className="py-2.5 pr-3">
                      <div className="flex flex-wrap gap-1">
                        {r.is_entry && (
                          <span className="px-1.5 py-0.5 rounded-control text-[10.5px] font-medium border border-garnet/50 text-garnet bg-garnet/10 whitespace-nowrap">
                            Entry point
                          </span>
                        )}
                        {r.is_crown_jewel && (
                          <span className="px-1.5 py-0.5 rounded-control text-[10.5px] font-medium border border-brass/60 text-brass bg-brass/10 whitespace-nowrap">
                            Crown jewel
                          </span>
                        )}
                        {r.node_id && (
                          <Link
                            to={`/map?node=${encodeURIComponent(r.node_id)}`}
                            className="text-[11px] text-peacock hover:underline whitespace-nowrap"
                          >
                            On map
                          </Link>
                        )}
                      </div>
                    </td>
                    <td className="py-2.5 text-right">
                      {showcase ? '—' : r.findings_count > 0 ? (
                        <Link
                          to="/approvals"
                          className="text-[13px] font-semibold text-saffron-dark tabular-nums hover:underline"
                        >
                          {r.findings_count}
                        </Link>
                      ) : (
                        <span className="text-[13px] text-ink-faint tabular-nums">0</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {filtered.length === 0 && (
              <div className="py-8 text-center text-ink-muted text-[13.5px]">No resources match these filters.</div>
            )}
          </section>
        </>
      )}

      <dialog ref={drawer} className="resource-drawer" onClose={()=>setSelected(null)} onClick={e=>{if(e.target===drawer.current) drawer.current?.close();}} aria-labelledby="resource-title">
        {selected && <div className="drawer-body"><div className="panel-heading"><span>Resource details</span><button aria-label="Close details" onClick={()=>drawer.current?.close()}><X size={18}/></button></div>
        <small>{SOURCE_LABELS[selected.source] || selected.source}</small><h2 id="resource-title">{selected.name}</h2><p className="resource-id">{selected.resource_id}</p><dl>{Object.entries({Type:selected.type,Account:selected.account_id,Region:selected.region,Classification:selected.data_class,'Graph role':[selected.is_entry && 'Entry point',selected.is_crown_jewel && 'Crown jewel'].filter(Boolean).join(', ') || 'Standard entity',...selected.tags}).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value || 'Unknown'}</dd></div>)}</dl>
        {selected.node_id && <Link className="console-btn" to={'/map?node='+encodeURIComponent(selected.node_id)}>View on graph <ChevronRight size={15}/></Link>}</div>}
      </dialog>
      {data?.coverage && <CoverageTable coverage={data.coverage} />}

      <FooterTitleBlock
        scanId={showcase ? 'Sample graph' : lastScan?.scan_id || 'no scan yet'}
        region={(lastScan?.regions && lastScan.regions.join(', ')) || ''}
        scannedTime={lastScan?.scanned_at ? timeAgo(lastScan.scanned_at) : '—'}
        isOnDevice={!showcase}
      />
    </div>
  );
};

export default InventoryPage;
