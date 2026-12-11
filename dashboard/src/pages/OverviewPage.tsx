import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { getInitialOverview, getInitialGraph, getOverview, getGraph } from '../api';
import { OverviewPayload, GraphPayload } from '../types';
import { useLiveData } from '../hooks/useLiveData';
import { LocalDataNotice } from '../components/common/LocalDataNotice';
import { useBudgetStore } from '../store/budgetStore';
import { useFindingsStore } from '../store/findingsStore';
import { useWorkspaceStore } from '../store/workspaceStore';
import { AttackGraphCanvas } from '../components/graph/AttackGraphCanvas';
import { ComplianceList } from '../components/overview/ComplianceList';
import { FooterTitleBlock } from '../components/layout/FooterTitleBlock';
import { Activity, ArrowRight, Boxes, ChevronRight, ClipboardCheck, Diamond, GitBranch, Layers, Network, ShieldAlert, SlidersHorizontal } from 'lucide-react';

export const OverviewPage: React.FC = () => {
  const navigate = useNavigate();
  const { k } = useBudgetStore();
  const { runtimeTarget, workspaceRevision, tenant, lastScan, openOnboardingModal, dataSource } = useWorkspaceStore();
  const local = runtimeTarget === 'local';
  const noScan = local && !lastScan && dataSource === 'none';
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const findings = useFindingsStore((s) => s.findings);

  // Initial render: empty against the local engine, the fictional sample on the showcase.
  // A failed refresh keeps the last loaded results and the notice labels them with their scan time.
  const live = useLiveData<{ overview: OverviewPayload; graph: GraphPayload }>(
    async () => {
      const [overview, graph] = await Promise.all([getOverview(k), getGraph()]);
      return { overview, graph };
    },
    [k, findings, runtimeTarget, workspaceRevision],
    () => ({ overview: getInitialOverview(k), graph: getInitialGraph() })
  );
  const { overview, graph } = live.data;

  const severity = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'] as const;
  const [filter, setFilter] = useState<string>('All');
  const visible = findings.filter(f => filter === 'All' || f.severity === filter);
  const selectedNode = graph.nodes.find(n => n.id === selectedNodeId);
  const pending = findings.filter(f => f.auto_apply_status === 'NEEDS_APPROVAL' || f.auto_apply_status === 'ESCALATED').length;
  const metrics = [
    {label:'Graph entities', value:graph.nodes.length, icon:Boxes, to:'/map', color:'sea'},
    {label:'Security findings', value:findings.length, icon:ShieldAlert, to:'#board-findings', color:'red'},
    {label:'Crown jewels', value:graph.nodes.filter(n=>n.isCrownJewel).length, icon:Diamond, to:'/map', color:'gold'},
    {label:'Awaiting review', value:pending, icon:ClipboardCheck, to:'/approvals', color:'blue'},
  ];
  return <div className="board">
    <div className="crumb">Workspace <ChevronRight/> Overview</div>
    <div className="board-heading"><div><h1>Security overview</h1><p className="board-sub">{noScan ? 'No scan yet' : local ? 'Local workspace' : tenant.orgName + ' · Sample workspace'}{overview.region && !noScan ? '  /  ' + overview.region : ''}</p></div>
    <Link to="/connections" className="console-btn"><Layers size={15}/> Connections</Link></div>
    {noScan && <button className="console-btn" onClick={openOnboardingModal}>Run your first scan <ArrowRight size={15}/></button>}
    <LocalDataNotice loading={live.loading} loaded={live.loaded} error={live.error} onRetry={live.reload} subject="attack paths and findings"/>
    <div className="metric-grid">{metrics.map(({label,value,icon:Icon,to,color})=><button key={label} className="metric-card" onClick={()=>{if(to.startsWith('#')) {setFilter('All'); document.getElementById('board-findings')?.scrollIntoView({block:'start'});} else navigate(to);}}>
      <span className={'metric-icon '+color}><Icon size={17}/></span><span>{label}</span><strong>{local && !live.loaded && live.loading ? '—' : value}</strong><ChevronRight size={15} className="metric-arrow"/></button>)}</div>
    <div className="board-columns">
    <section className="workspace-panel graph-panel"><div className="panel-heading"><span><Network size={17}/>Exposure graph</span><Link to="/map">Open explorer <ArrowRight size={14}/></Link></div>
      <AttackGraphCanvas nodes={graph.nodes} edges={graph.edges} interdiction={overview.interdiction} selectedId={selectedNodeId} onSelect={setSelectedNodeId} height={252}/>
      <div className="panel-foot"><span>{selectedNode ? selectedNode.label : graph.nodes.length+' entities · '+graph.edges.length+' relationships'}</span>{selectedNode && <Link to={'/map?node='+encodeURIComponent(selectedNode.id)}>Inspect entity →</Link>}</div></section>
    <section className="workspace-panel severity-panel"><div className="panel-heading"><span><SlidersHorizontal size={17}/>Finding severity</span></div>
      <div className="severity-total"><strong>{findings.length}</strong><span>total findings</span></div>
      <div className="severity-list">{severity.map(level=>{const count=findings.filter(f=>f.severity===level).length; return <button key={level} onClick={()=>{setFilter(level);document.getElementById('board-findings')?.scrollIntoView({block:'start'});}}><span className="level-label"><i data-tone={level}/>{level.toLowerCase()}</span><span className="level-track"><i data-tone={level} style={{width:(findings.length ? count/findings.length*100 : 0)+'%'}}/></span><b>{count}</b></button>})}</div>
      <Link className="panel-foot" to="/plan"><span><GitBranch size={14}/> Budgeted fix plan</span><ArrowRight size={15}/></Link></section></div>
    <section className="workspace-panel" id="board-findings"><div className="panel-heading"><span><ShieldAlert size={17}/>Findings</span><select aria-label="Filter findings by severity" value={filter} onChange={e=>setFilter(e.target.value)}>{['All',...severity].map(x=><option key={x} value={x}>{x==='All'?'All severities':x}</option>)}</select></div>
      <div className="board-table-wrap"><table className="board-table"><thead><tr><th>Finding</th><th>Severity</th><th>Resource</th><th>Review</th></tr></thead><tbody>{visible.slice(0,6).map(f=><tr key={f.finding_id}><td><Link to={'/approvals?finding='+encodeURIComponent(f.finding_id)}>{f.title || f.rule_title || f.rule_id}</Link></td><td><span className="level-label"><i data-tone={f.severity}/>{f.severity.toLowerCase()}</span></td><td>{f.resource_id}</td><td>{(f.auto_apply_status || f.status).replace(/_/g,' ').toLowerCase()}</td></tr>)}</tbody></table></div>
      {!visible.length && <p className="empty-note">No findings in this view.</p>}<div className="panel-foot"><span>Showing {Math.min(visible.length,6)} of {visible.length}</span><Link to="/approvals">Review queue <ArrowRight size={14}/></Link></div></section>
    <section className="workspace-panel"><div className="panel-heading"><span><Activity size={17}/>Control posture</span><Link to="/compliance">Compliance <ArrowRight size={14}/></Link></div><div className="p-4"><ComplianceList rules={overview.compliance}/></div></section>
    <FooterTitleBlock scanId={overview.scan_id} region={overview.region} scannedTime={overview.scanned_time} isOnDevice={overview.is_on_device}/>
  </div>;
};
