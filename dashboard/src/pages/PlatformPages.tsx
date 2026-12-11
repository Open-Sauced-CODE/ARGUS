import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Activity, ArrowRight, BookOpen, Boxes, Cable, Check, ChevronRight, CircleDot, Cloud, Code2, Database, FileJson, Fingerprint, GitBranch, History, Layers, LockKeyhole, Network, Radar, Search, Server, ShieldCheck, Workflow } from 'lucide-react';
import { useWorkspaceStore } from '../store/workspaceStore';

// Curated scenarios run entirely in the browser, independent of the selected tenant.
const features = [
  { id: 'data-security', name: 'Data security', icon: Database, group: 'Data governance', object: 'Payroll export', summary: 'Trace a sensitive copy across the primary store, replica and recovery boundary.', steps: [
    ['Inspect classification', 'PII detected in a sample', 'A sample of the production export contains payroll identifiers. Older versions remain uninspected.'],
    ['Trace replica', 'Destination check pending', 'The replica belongs to a separate custodian. A successful source check leaves the destination obligation open.'],
    ['Review retention', 'Preserve held copy', 'The recovery owner confirmed the hold. Ordinary-reader access and the protected recovery read require separate checks.']] },
  { id: 'workflows', name: 'Agent workflows', icon: Workflow, group: 'Automation', object: 'Sensitive-access review', summary: 'Follow an investigation through specialist handoffs and an owner decision.', steps: [
    ['Investigate', 'Evidence collected', 'The investigation worker attaches an access observation to the bucket revision. The ownership worker independently resolves the deployment receipt.'],
    ['Join evidence', 'Owner decision required', 'Both workers matched the asset. The data owner must confirm that the settlement reader needs continued access.'],
    ['Verify proposal', 'Awaiting independent check', 'A signed owner answer would allow a typed proposal. Verification still needs a deployment receipt and a fresh service check.']] },
  { id: 'incidents', name: 'Runtime incidents', icon: Radar, group: 'Detection & response', object: 'Payroll gateway alert', summary: 'Separate a sensor alert, enforcement evidence and the protected service check.', steps: [
    ['Receive alert', 'Sensor rule matched', 'A synthetic gateway event identifies an inbound request. The alert alone cannot establish an object read.'],
    ['Correlate', 'Request matched to service', 'The service route and deployment revision match the recorded trace. A second route supports the approved payroll job.'],
    ['Inspect outcome', 'Restriction expired', 'The recorded rehearsal shows a denied test request, a successful protected request and a restored gateway rule.']] },
  { id: 'retrieval', name: 'Evidence assistant', icon: BookOpen, group: 'Investigation', object: 'Payroll access question', summary: 'Explore a cited answer assembled from a scoped runbook and owner evidence.', steps: [
    ['Ask a question', 'Which access must survive?', 'The analyst asks whether the scheduled payroll reader should retain access to the export.'],
    ['Inspect citations', 'Two scoped sources', 'The case references the settlement runbook revision 4 and owner attestation revision 2. Neither supplies current deployment evidence.'],
    ['Remove source', 'Answer withheld', 'With the owner attestation withdrawn, the required access is unresolved. Route the question back to its custodian.']] },
  { id: 'identities', name: 'AI & service identities', icon: Fingerprint, group: 'Identity', object: 'Finance assistant', summary: 'Inspect a service identity, its tool grant and the data behind its retrieval index.', steps: [
    ['Select identity', 'Finance assistant', 'This sample identity calls a retrieval tool for the payroll service.'],
    ['Follow grant', 'Index reader', 'The tool has an observed index grant. Its source bucket and cached index have separate owners.'],
    ['Review revocation', 'Index review open', 'Revoking source access leaves an independent obligation to review cached data and its retention policy.']] },
  { id: 'history', name: 'Audit history', icon: History, group: 'Governance', object: 'Bucket approval', summary: 'Compare the approval-time record with a reconstruction after late evidence.', steps: [
    ['At approval', 'Source scope verified', 'The reviewer saw the source revision and the signed recovery obligation.'],
    ['Late observation', 'Replica discovered', 'A delayed restore event added a destination outside the earlier evidence boundary.'],
    ['Compare views', 'Destination reopened', 'The past decision remains reproducible. The current case includes a new destination review.']] },
  { id: 'dormancy', name: 'Dormant assets', icon: Server, group: 'Data governance', object: 'Standby volume', summary: 'Distinguish long idle intervals from maintenance windows and recovery assets.', steps: [
    ['Inspect activity', 'No workload events', 'The sample volume is detached and the observation window includes a telemetry gap.'],
    ['Check purpose', 'Recovery standby', 'The owner identified a scheduled recovery rehearsal. Repeated scans do not increase elapsed inactivity.'],
    ['Record disposition', 'Preserve for recovery', 'Retain the volume and reopen the case when the documented purpose expires.']] },
  { id: 'guardrails', name: 'Preventive guardrails', icon: ShieldCheck, group: 'Governance', object: 'Storage policy candidate', summary: 'Rehearse a proposed policy against legitimate business operations.', steps: [
    ['Select policy', 'Restrict external reads', 'The candidate targets access outside the declared trust boundary.'],
    ['Simulate', 'Recovery job affected', 'The archived recovery principal would lose a required read in this synthetic replay.'],
    ['Review exception', 'Decision pending', 'Route the proposed exception to the data owner with the exact principal, scope and expiry.']] },
  { id: 'custody', name: 'Cross-team verification', icon: LockKeyhole, group: 'Governance', object: 'Replica custodian', summary: 'Request a scoped fact while keeping the underlying policy in its owner’s account.', steps: [
    ['Compare repairs', 'One unknown grant', 'Two candidate repairs differ in whether the settlement role retains decryption access.'],
    ['Request answer', 'One permitted predicate', 'The key owner can disclose a scoped decision for this revision without exporting the full policy.'],
    ['Change revision', 'Answer expired', 'A changed key grant invalidates the affected answer and returns the case to review.']] },
];

function featureUrl(id: string) {
  return ['data-security', 'incidents', 'workflows'].includes(id) ? '/' + id : '/previews/' + id;
}

export function PreviewLibrary() {
  const [search, setSearch] = useState('');
  const shown = features.filter(f => (f.name + f.group + f.summary).toLowerCase().includes(search.toLowerCase()));
  return <div className="board"><div className="crumb">Platform <ChevronRight /> Feature previews</div>
    <h1>Feature previews</h1><p className="board-sub">Explore upcoming capabilities using fictional, read-only scenarios.</p>
    <label className="field-search"><Search size={16}/><input type="search" aria-label="Search feature previews" placeholder="Find a capability…" value={search} onChange={e=>setSearch(e.target.value)}/></label>
    <div className="directory-grid">{shown.map(({id,name,icon:Icon,group,summary})=><Link key={id} to={featureUrl(id)} className="directory-card"><span className="tile-icon"><Icon/></span><small>{group}</small><h2>{name}</h2><p>{summary}</p><span className="card-link">Explore demo <ArrowRight size={15}/></span></Link>)}</div>
    {!shown.length && <p role="status">No previews match this search.</p>}</div>;
}

export function FeaturePreview({feature}: {feature?: string}) {
  const params = useParams();
  const item = features.find(f=>f.id === (feature ?? params.feature));
  if (!item) return <div className="board"><h1>Preview unavailable</h1><Link to="/previews">Browse all previews</Link></div>;
  return <Scenario key={item.id} item={item}/>;
}
function Scenario({item}: {item: typeof features[number]}) {
  const [active,setActive] = useState(0);
  const Icon = item.icon;
  const step = item.steps[active];
  return <div className="board"><div className="crumb"><Link to="/previews">Feature previews</Link><ChevronRight/>{item.name}</div>
    <div className="board-heading"><h1>{item.name}</h1><span className="preview-tag">Coming soon</span></div><p className="board-sub">{item.summary}</p>
    <section className="workspace-panel"><div className="panel-heading"><span><Icon size={18}/>{item.object}</span><span className="quiet-tag">Fictional demo</span></div>
    <div className="scenario-grid"><div className="scenario-steps">{item.steps.map(([title],i)=><button key={title} aria-pressed={active===i} onClick={()=>setActive(i)}>{i<active?<Check size={16}/>:<CircleDot size={16}/>} {title}<ChevronRight size={14}/></button>)}</div>
    <div className="scenario-detail" aria-live="polite"><small>Step {active+1} of {item.steps.length}</small><h2>{step[1]}</h2><p>{step[2]}</p><button className="console-btn" onClick={()=>setActive((active+1)%item.steps.length)}>{active+1===item.steps.length?'Restart demo':'Next step'} <ArrowRight size={15}/></button></div></div></section>
    <Link className="card-link" to="/previews">Browse all feature demos <ArrowRight size={15}/></Link></div>;
}

const connections = [
  {name:'Amazon Web Services', group:'Cloud',icon:Cloud,detail:'Discover resources using a scoped, read-only role.'},
  {name:'Terraform folder', group:'Code',icon:Code2,detail:'Scan configuration and variable files on your device.'},
  {name:'Terraform plan', group:'Code',icon:FileJson,detail:'Review the resources described in a plan JSON export.'},
  {name:'GitHub repository', group:'Code',icon:GitBranch,detail:'Select a repository as the source for a local scan.'},
  {name:'S3-compatible storage', group:'Storage',icon:Boxes,detail:'Preview the proposed private object-store review.',demo:'data-security'},
  {name:'Firewall events', group:'Runtime',icon:Activity,detail:'Explore gateway events and service verification.',demo:'incidents'},
  {name:'Custodian attestations', group:'Governance',icon:Network,detail:'Explore signed answers from an independent owner.',demo:'custody'},
];
export function ConnectionsPage() {
  const [category,setCategory] = useState('All');
  const [search,setSearch] = useState('');
  const open=useWorkspaceStore(s=>s.openOnboardingModal);
  const shown=connections.filter(c=>(category==='All'||category===c.group)&&c.name.toLowerCase().includes(search.toLowerCase()));
  return <div className="board"><div className="crumb">Platform <ChevronRight/> Connections</div><h1>Connections</h1><p className="board-sub">Choose an infrastructure source or explore a planned integration.</p>
    <label className="field-search"><Search size={16}/><input type="search" aria-label="Search connections" placeholder="Search connections…" value={search} onChange={e=>setSearch(e.target.value)}/></label>
    <div className="catalog"><div className="catalog-filters">{['All',...new Set(connections.map(c=>c.group))].map(g=><button key={g} aria-pressed={category===g} onClick={()=>setCategory(g)}><Layers size={14}/>{g}<small>{connections.filter(c=>g==='All'||c.group===g).length}</small></button>)}</div>
    <div className="directory-grid">{shown.map(c=><article key={c.name} className="directory-card"><span className="tile-icon"><c.icon/></span><small>{c.demo?'Coming soon':'Local engine'}</small><h2>{c.name}</h2><p>{c.detail}</p>{c.demo?<Link className="card-link" to={featureUrl(c.demo)}>View demo <ArrowRight size={15}/></Link>:<button className="card-link" onClick={open}><Cable size={15}/> Open scan setup</button>}</article>)}{!shown.length&&<p role="status">No matching connections.</p>}</div></div></div>;
}
