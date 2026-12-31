// Change control console: change requests with four-eyes approval, dry run and
// scheduling; the freeze calendar; release history with revision/package diffs
// and one-click rollback; environment and deployment comparison; listener-port
// conflicts; and the change policy. API: /api/change-control/*.
// Every value from the API is rendered through esc(); actions use data-chg
// attributes and one delegated click handler (no inline script). Dialogs reuse
// prodDialog() from production.js (scrollable body, actions always visible),
// so this file must load after production.js.
const chg={tab:'overview',serial:0,status:'',inbox:[],release:{deploymentId:'',from:'',to:'current'},
  compare:{packageId:'',environments:'',from:'',to:'',left:'',right:''},result:{diff:null,envs:null,versions:null,deployments:null}};
const CHG_TABS=[['overview','Overview',false],['inbox','My approvals',false],['changes','Change requests',false],['calendar','Freeze calendar',false],['releases','Release history',false],
  ['compare','Compare',false],['conflicts','Conflicts',false],['policy','Policy',true]];
const CHG_ACTIONS=[['start','Start'],['stop','Stop'],['restart','Restart'],['redeploy','Redeploy saved configuration'],['upgrade','Upgrade to a package version'],['revert','Roll back to a revision'],['undeploy','Undeploy']];
const CHG_DAYS=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
const CHG_STATUSES=['PENDING_APPROVAL','APPROVED','EXECUTING','COMPLETED','PARTIALLY_FAILED','FAILED','REJECTED','CANCELLED','EXPIRED'];
const CHG_INBOX_TYPES={change:'Change request',promotion:'Promotion',release:'Release',rollout:'Rollout wave'};
// Inbox actions only call the existing approve/reject endpoints.
const CHG_INBOX_PATH=/^\/api\/(change-control\/requests|production\/promotions|production\/rollouts)\/[A-Za-z0-9_.:-]+\/(approve|reject|promote|abort)$/;
function chgTech(){return state.session?.teamId==='technology-team'}
function chgCanManage(){return chgTech()||(state.session?.roles||[]).includes('Application Manager')}
function chgTabs(){return CHG_TABS.filter(([, ,tech])=>!tech||chgTech())}
function chgButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-chg="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function chgTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table chg-table"><thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function chgValue(value){if(value==null)return '<em class="chg-none">—</em>';if(typeof value==='object')return `<code>${esc(JSON.stringify(value))}</code>`;return esc(String(value))}
function chgDeployments(){return (state.deployments||[]).filter(d=>d.state!=='UNDEPLOYED')}
function chgDeploymentLabel(d){return `${d.application||d.id} · ${d.environment||''} · ${d.packageId||''}${chgTech()&&d.teamId?` · ${teamName(d.teamId)}`:''}`}
function chgDeploymentOptions(blank='Choose a deployment'){return [['',blank],...chgDeployments().map(d=>[d.id,chgDeploymentLabel(d)])]}
function chgPackageOptions(blank='Choose a package version'){return [['',blank],...(state.applications||[]).map(p=>[`${p.packageId}|${p.teamId||''}`,`${p.applicationName||p.artifact||''} · ${p.packageId}${chgTech()?` · ${teamName(p.teamId)}`:''}`])]}
function chgSplitPackage(value){const index=String(value||'').lastIndexOf('|');return index<0?[value,'']:[value.slice(0,index),value.slice(index+1)]}
function chgRisk(risk){return `<em class="prod-tag${risk==='high'?' danger':''}">${esc(risk||'medium')} risk</em>`}
function chgLocalInput(name,iso){let value='';if(iso){const date=new Date(iso);if(!Number.isNaN(date.getTime()))value=prodLocal(date)}return input(name,value,'datetime-local')}

// ------------------------------------------------------------------- render
function renderChangeControl(){
  if(!chgTabs().some(([id])=>id===chg.tab))chg.tab='overview';
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs chg-tabs" role="tablist" aria-label="Change control">${chgTabs().map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===chg.tab}" class="${id===chg.tab?'active':''}" data-chg="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="chgPanel"><div class="empty">Loading…</div></div>`;
  chgLoad();
}
async function chgLoad(){
  const serial=++chg.serial,tab=chg.tab;
  try{let stats=null;const html=await CHG_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===chg.serial&&state.view==='changeControl'&&q('#chgPanel')){if(stats)setStats(stats);q('#chgPanel').innerHTML=html}}
  catch(error){if(serial===chg.serial&&q('#chgPanel'))q('#chgPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function chgAfter(message){toast(message);await chgLoad()}

function chgSummaryRows(values){return values.map(c=>`<tr><td><b>${esc(c.title)}</b><small>${esc(c.ticket||'no ticket')} · ${esc(c.actions)} action(s)${c.protected?' · protected':''}</small></td><td>${status(c.status)}</td><td>${chgRisk(c.risk)}</td><td>${esc((c.applications||[]).join(', ')||'—')}<small>${esc((c.environments||[]).join(', '))}</small></td><td>${esc(c.approvals)}/${esc(c.requiredApprovals)}</td><td>${c.scheduledFor?fmt(c.scheduledFor):'<small>On demand</small>'}${c.notAfter?`<small>until ${fmt(c.notAfter)}</small>`:''}</td><td>${esc(c.requestedBy||'')}<small>${fmt(c.requestedAt)}</small></td><td class="prod-row-actions">${chgButton('Open','change-open',c.id)}</td></tr>`)}
function chgFreezeRows(values){return values.map(f=>`<tr><td><b>${esc(f.name)}</b>${f.active?' <em class="prod-tag danger">active now</em>':''}<small>${esc(f.reason||'')}</small></td><td>${fmt(f.startsAt)}<small>until ${fmt(f.endsAt)}</small></td><td>${esc((f.environments||[]).join(', ')||'All environments')}<small>${esc((f.dataPlaneIds||[]).join(', ')||(chgTech()?'All machines':''))}</small></td></tr>`)}

const CHG_RENDER={
  async overview(){
    const o=await api('/api/change-control/overview');const counts=o.counts||{};
    (this.setStats||setStats)([metric(counts.PENDING_APPROVAL||0,'AWAITING APPROVAL','Changes waiting for independent sign-off'),metric((o.scheduled||[]).length,'SCHEDULED','Approved changes with a planned time'),
      metric((o.activeFreezes||[]).length+(o.maintenanceFreezeActive?1:0),'ACTIVE FREEZES','Calendar and maintenance freezes now'),metric((counts.FAILED||0)+(counts.PARTIALLY_FAILED||0),'FAILED CHANGES','Retained change requests that failed')]);
    const p=o.policy||{};
    const policy=prodDetail([['Protected environments',esc((p.protectedEnvironments||[]).join(', ')||'None')],['Approvals for protected changes',esc(p.requiredApprovals)],
      ['Approvals for other changes',esc(p.unprotectedApprovals)],['Requester may approve',esc(p.allowSelfApproval?'Yes':'No (four-eyes)')],['Change ticket',esc(p.requireTicket?`Required for protected changes${p.ticketPattern?` (pattern ${p.ticketPattern})`:''}`:'Optional')],
      ['Direct changes to protected environments',p.enforceDirectChanges?'<span class="prod-bad">Refused: use a change request</span>':'<span>Allowed (not enforced)</span>']]);
    const tiles=[['inbox','My approvals','Everything waiting for your decision in one list: change requests, promotions, releases and rollout waves.'],['changes','Change requests','Bundle start, stop, restart, redeploy, upgrade and rollback actions with a ticket and release notes. Dry run, approve, schedule and execute.'],
      ['calendar','Freeze calendar','Recurring weekly and dated freezes per environment or machine. Deployment changes in scope are refused; emergency overrides are audited.'],
      ['releases','Release history','Every revision of a deployment with the full state, diffs between any two revisions and one-click rollback.'],
      ['compare','Compare','Environment profiles side by side with missing and blank values, package version diffs and deployment comparison.'],
      ['conflicts','Conflicts','Listener ports used by more than one deployment on the same machine, and duplicate placements.']];
    return panel('Change policy','How deployment changes are governed',policy,chgTech()?chgButton('Edit policy','tab','policy'):'')
      +panel('Awaiting approval','Approvers cannot sign off their own change',chgTable(['Change','Status','Risk','Applications','Approvals','Schedule','Requested','Actions'],chgSummaryRows(o.awaitingApproval||[]),'Nothing is waiting for approval.'))
      +panel('Scheduled changes','Run automatically at the planned time unless a freeze is active',chgTable(['Change','Status','Risk','Applications','Approvals','Schedule','Requested','Actions'],chgSummaryRows(o.scheduled||[]),'No scheduled changes.'))
      +panel('Freezes in the next 14 days',o.maintenanceFreezeActive?'A maintenance-window change freeze is also active now':'Calendar freezes',chgTable(['Freeze','When','Scope'],chgFreezeRows(o.upcomingFreezes||[]),'No freezes in the next 14 days.'))
      +`<div class="prod-tiles">${tiles.map(([id,title,text])=>`<button type="button" class="prod-tile" data-chg="tab" data-id="${esc(id)}"><b>${esc(title)}</b><small>${esc(text)}</small></button>`).join('')}</div>`;
  },

  async inbox(){
    const data=await api('/api/change-control/inbox');chg.inbox=data.items||[];
    const counts=data.counts||{};
    (this.setStats||setStats)([metric(data.count||0,'AWAITING YOU','Items you can approve now'),metric(counts.change||0,'CHANGE REQUESTS'),metric((counts.promotion||0)+(counts.release||0),'PROMOTIONS & RELEASES'),metric(counts.rollout||0,'ROLLOUT WAVES')]);
    const rows=chg.inbox.map((item,index)=>`<tr><td class="chg-inbox-type">${esc(CHG_INBOX_TYPES[item.type]||item.type)}</td><td><b>${esc(item.title)}</b><small>${esc(item.detail||'')}${item.ticket?` · ${esc(item.ticket)}`:''}${item.packageId?` · ${esc(item.packageId)}`:''}${item.source?` · ${esc(item.source)}`:''}</small>${(item.failedChecks||[]).length?`<small class="prod-bad">Checks failing: ${esc(item.failedChecks.join(', '))}</small>`:''}</td><td>${esc((item.applications||[]).join(', ')||'')}<small>${esc((item.environments||[]).filter(Boolean).join(', '))}</small>${item.risk?chgRisk(item.risk):''}</td><td>${item.requiredApprovals!=null?`${esc(item.approvals??0)}/${esc(item.requiredApprovals)}`:'—'}</td><td>${esc(item.requestedBy||'')}<small>${fmt(item.requestedAt)}</small>${item.teamId&&(chgTech()||(state.session?.teams||[]).length>1)?`<small>${esc(teamName(item.teamId))}</small>`:''}</td><td class="prod-row-actions"><div class="chg-inbox-actions">${chgButton(item.type==='rollout'?'Promote':'Approve','inbox-approve',String(index),'primary')}${chgButton(item.rejectLabel||'Reject','inbox-reject',String(index),'danger')}${item.type==='change'?chgButton('Open','change-open',item.id):''}</div></td></tr>`);
    return panel('Awaiting my approval','Change requests, promotions, releases and rollout waves you can decide on now. Your own requests and items you already decided are not listed (four-eyes).',
      chgTable(['Type','Item','Scope','Approvals','Requested','Actions'],rows,'Nothing is waiting for your approval.'),chgButton('Refresh','refresh'));
  },

  async changes(){
    const values=await api('/api/change-control/requests'+prodQuery({status:chg.status,limit:300}));
    const filter=`<form class="prod-filter chg-filter" data-chg-form="changes">${field('Status',select('status',[['','Any status'],['PENDING_APPROVAL,APPROVED,EXECUTING','Open'],...CHG_STATUSES.map(s=>[s,s])],chg.status))}<button type="submit">Filter</button></form>`;
    return panel('Change requests','Every decision and execution is recorded in the audit trail with who and when.',
      filter+chgTable(['Change','Status','Risk','Applications','Approvals','Schedule','Requested','Actions'],chgSummaryRows(values),'No change requests match.'),
      chgCanManage()?chgButton('New change','change-new','','primary'):'');
  },

  async calendar(){
    const [rules,upcoming]=await Promise.all([api('/api/change-control/freeze-calendar'),api('/api/change-control/freeze-calendar/upcoming?days=30')]);
    const tech=chgTech();
    const rows=rules.map(r=>`<tr><td><b>${esc(r.name)}</b>${r.activeNow?' <em class="prod-tag danger">active now</em>':''}${r.enabled===false?' <em class="prod-tag">disabled</em>':''}<small>${esc(r.reason||'')}</small></td><td>${esc(r.summary)}</td><td>${esc((r.environments||[]).join(', ')||'All environments')}<small>${esc((r.dataPlaneIds||[]).join(', ')||(tech?'All machines':''))}</small></td><td>${esc(r.createdBy||'')}<small>${fmt(r.createdAt)}</small></td><td class="prod-row-actions">${tech?chgButton('Edit','freeze-edit',r.id)+chgButton('Delete','freeze-delete',r.id,'danger'):''}</td></tr>`);
    return `<p class="notice">During a freeze, deployment changes in scope are refused (HTTP 423); stop and kill stay allowed. Technology Team operators can override in an emergency; each override is audited. Scheduled changes wait until the freeze ends.</p>`
      +panel('Freeze rules','Weekly times are UTC and may cross midnight',chgTable(['Freeze','When','Scope','Created','Actions'],rows,'No freeze rules.'),tech?chgButton('New freeze','freeze-new','','primary'):'')
      +panel('Next 30 days','Occurrences of every rule',chgTable(['Freeze','When','Scope'],chgFreezeRows(upcoming),'No freezes in the next 30 days.'));
  },

  async releases(){
    const r=chg.release;
    const picker=`<form class="prod-filter chg-filter" data-chg-form="release">${field('Deployment',select('deploymentId',chgDeploymentOptions(),r.deploymentId,'required'))}<button type="submit">Show history</button></form>`;
    if(!r.deploymentId)return panel('Release history','Choose a deployment to see its releases',picker);
    const h=await api(`/api/change-control/releases/${encodeURIComponent(r.deploymentId)}`);
    const manage=chgCanManage();
    const revisionOptions=[...h.revisions.map(v=>[String(v.revision),`#${v.revision} · ${v.action} · ${v.state?.packageId||''}`])];
    const rows=h.revisions.map(v=>`<tr><td><b>#${esc(v.revision)}</b>${v.current?' <em class="prod-tag">latest</em>':''}<small>${fmt(v.time)}</small></td><td>${esc(v.action)}<small>${esc(v.detail||'')}</small></td><td>${esc(v.actor||'')}</td><td>${esc(v.state?.packageId||'—')}<small>${esc(v.state?.environment||'')}${v.state?.instances!=null?` · ${esc(v.state.instances)} instance(s)`:''}</small></td><td>${esc((v.changed||[]).join(', ')||'—')}</td><td class="prod-row-actions">${chgButton('Diff with current','release-diff',String(v.revision))}${manage&&v.rollbackable?chgButton('Roll back','release-rollback',String(v.revision),'primary'):''}</td></tr>`);
    const versions=h.versions.map(v=>`<li><b>${esc(v.packageId)}</b> <small>since ${fmt(v.since)} (revision ${esc(v.revision)}) by ${esc(v.by||'')}</small></li>`).join('');
    const diffForm=revisionOptions.length?`<form class="prod-filter chg-filter" data-chg-form="revision-diff">${field('From revision',select('from',revisionOptions,r.from||revisionOptions[revisionOptions.length-1][0]))}${field('To',select('to',[['current','Current state'],...revisionOptions],r.to||'current'))}<button type="submit">Compare</button></form>`:'';
    const changes=chgSummaryRows(h.changeRequests||[]);
    const staged=(h.rollouts||[]).map(x=>`<tr><td><b>${esc(x.name||x.id)}</b></td><td>${status(x.status)}</td><td>${esc(x.previousPackageId||'')} → ${esc(x.targetPackageId||'')}</td><td>${fmt(x.createdAt)}</td></tr>`);
    return picker+panel(`${h.application} · ${h.environment}`,`${h.dataPlaneId} · ${h.state} · runs ${h.packageId}`,
        `${h.historyTruncated?'<p class="notice">Older revisions are no longer retained; states are folded from the oldest retained revision.</p>':''}<h3 class="chg-subtitle">Versions</h3><ul class="chg-versions">${versions||'<li>No version history.</li>'}</ul>`+diffForm+`<div id="chgRevisionDiff">${chg.result.diff?chgRenderRevisionDiff(chg.result.diff):''}</div>`)
      +panel('Revisions','Roll back restores the package version and the configuration of that revision through an approved change request',chgTable(['Revision','Action','By','Version','Changed','Actions'],rows,'No revisions.'))
      +panel('Change requests','Changes that included this deployment',chgTable(['Change','Status','Risk','Applications','Approvals','Schedule','Requested','Actions'],changes,'No change requests.'))
      +panel('Staged rollouts','Production rollouts that included this deployment',chgTable(['Rollout','Status','Version','Created'],staged,'No rollouts.'));
  },

  async compare(){
    const c=chg.compare,packageOptions=chgPackageOptions();
    const envForm=`<form class="prod-filter chg-filter" data-chg-form="compare-envs">${field('Package version',select('packageId',packageOptions,c.packageId,'required'))}${field('Environments (comma separated, blank for all)',input('environments',c.environments,'text','maxlength="500"'))}<button type="submit">Compare environments</button></form>`;
    const versionForm=`<form class="prod-filter chg-filter" data-chg-form="compare-versions">${field('From version',select('from',packageOptions,c.from,'required'))}${field('To version',select('to',packageOptions,c.to,'required'))}<button type="submit">Diff versions</button></form>`;
    const deploymentForm=`<form class="prod-filter chg-filter" data-chg-form="compare-deployments">${field('Left deployment',select('left',chgDeploymentOptions(),c.left,'required'))}${field('Right deployment',select('right',chgDeploymentOptions(),c.right,'required'))}<button type="submit">Compare deployments</button></form>`;
    return panel('Environment profiles','Property values per environment. Secret values are never shown; missing and blank values are flagged.',envForm+`<div id="chgEnvResult">${chg.result.envs?chgRenderEnvironments(chg.result.envs):''}</div>`)
      +panel('Package versions','Tasks, properties, secrets, resources and code files that differ between two versions',versionForm+`<div id="chgVersionResult">${chg.result.versions?chgRenderPackageDiff(chg.result.versions):''}</div>`)
      +panel('Deployments','Two deployments side by side, for example test and production',deploymentForm+`<div id="chgDeploymentResult">${chg.result.deployments?chgRenderDeploymentCompare(chg.result.deployments):''}</div>`);
  },

  async conflicts(){
    const r=await api('/api/change-control/conflicts');
    const ports=r.portConflicts.map(p=>`<tr><td><b>${esc(p.port)}</b><small>${esc(p.dataPlaneId)}</small></td><td>${p.severity==='conflict'?'<em class="prod-tag danger">conflict</em>':'<em class="prod-tag">warning</em>'}<small>${esc(p.detail)}</small></td><td>${p.deployments.map(d=>`${esc(d.application||'')} · ${esc(d.environment||'')} <small>${esc(d.state||'')}${d.key?` · ${esc(d.key)}`:''}</small>`).join('')}</td></tr>`);
    const duplicates=r.duplicatePlacements.map(d=>`<tr><td><b>${esc(d.application)}</b><small>${esc(d.environment)}</small></td><td>${esc(d.dataPlaneId)}</td><td>${d.deployments.map(x=>`${esc(x.packageId||'')} <small>${esc(x.state||'')}</small>`).join('')}</td></tr>`);
    return `<p class="notice">Ports come from port-named properties of each deployment's environment profile (for example <code>http.port</code> or <code>listenPort</code>). Kubernetes machines are skipped because each pod has its own network. Change-request dry runs warn about these conflicts before a start or upgrade.</p>`
      +panel('Listener ports',`Checked ${r.checkedAt}`,chgTable(['Port','Severity','Deployments'],ports,'No port conflicts.'),chgButton('Refresh','refresh'))
      +panel('Duplicate placements','The same application and environment placed more than once on one machine',chgTable(['Application','Machine','Deployments'],duplicates,'No duplicate placements.'));
  },

  async policy(){
    const p=await api('/api/change-control/policy');
    return panel('Change policy','Applies to new change requests and to direct deployment changes',`<form class="chg-policy" data-chg-form="policy">
      ${field('Protected environments (comma separated)',input('protectedEnvironments',(p.protectedEnvironments||[]).join(', '),'text','maxlength="2000"'),'Matched case-insensitively against deployment environments.')}
      ${field('Approvals for protected changes',input('requiredApprovals',p.requiredApprovals,'number','min="0" max="10" required'))}
      ${field('Approvals for other changes',input('unprotectedApprovals',p.unprotectedApprovals,'number','min="0" max="10" required'))}
      ${checkbox('allowSelfApproval','The requester may approve their own change (not four-eyes)',p.allowSelfApproval)}
      ${checkbox('requireTicket','Require a change ticket for protected changes',p.requireTicket)}
      ${field('Ticket pattern (regular expression, optional)',input('ticketPattern',p.ticketPattern||'','text','maxlength="200" placeholder="CHG-[0-9]+"'))}
      ${checkbox('enforceDirectChanges','Refuse direct changes to protected environments (HTTP 428); require an approved change request',p.enforceDirectChanges)}
      ${field('Schedule at most this many days ahead',input('maxScheduleDays',p.maxScheduleDays,'number','min="1" max="366" required'))}
      <div class="modal-actions"><button class="primary" type="submit">Save policy</button></div></form>`);
  },
};

// ---------------------------------------------------------------- renderers
function chgRenderPlan(plan){
  const rows=(plan.actions||plan).map(r=>`<tr><td>${esc((r.index??0)+1)}</td><td><b>${esc(r.action)}</b><small>${esc(r.summary||'')}</small></td><td>${esc(r.application||r.deploymentId)}<small>${esc(r.environment||'')}${r.protected?' · protected':''}</small></td><td>${r.eligible?'<span class="prod-ok">Ready</span>':'<span class="prod-bad">Blocked</span>'}${(r.problems||[]).map(x=>`<small class="prod-bad">${esc(x)}</small>`).join('')}${(r.warnings||[]).map(x=>`<small>⚠ ${esc(x)}</small>`).join('')}</td></tr>`);
  const head=plan.actions?`<p class="chg-plan-summary">${esc(plan.eligible)} ready · ${esc(plan.blocked)} blocked · ${esc(plan.warnings)} warning(s) · ${esc(plan.requiredApprovals)} approval(s) required${plan.protected?' (protected environment)':''}${plan.ticketRequired?' · ticket required':''}<small>Evaluated for ${fmt(plan.evaluatedFor)}</small></p>`:'';
  return head+chgTable(['#','Action','Deployment','Check'],rows,'No actions.');
}
function chgRenderStateChanges(changes){return chgTable(['Field','From','To'],(changes||[]).map(c=>`<tr><td><b>${esc(c.field)}</b></td><td>${chgValue(c.from)}</td><td>${chgValue(c.to)}</td></tr>`),'No differences.')}
function chgRenderRevisionDiff(d){return `<h3 class="chg-subtitle">Revision ${esc(d.from)} → ${esc(d.to==='current'?'current state':`revision ${d.to}`)}</h3>`+chgRenderStateChanges(d.changes)+(d.packageDiff?chgRenderPackageDiff(d.packageDiff):'')+(d.packageDiffUnavailable?`<p class="notice">${esc(d.packageDiffUnavailable)}</p>`:'')}
function chgRenderPackageDiff(d){
  const s=d.summary||{};
  const tasks=(d.tasks||[]).map(t=>`<tr><td><b>${esc(t.name)}</b><small>${esc(t.id)}${t.starter?' · starter':''}</small></td><td><em class="prod-tag${t.change==='removed'?' danger':''}">${esc(t.change)}</em></td><td>${t.activityCount?`${esc(t.activityCount.from)} → ${esc(t.activityCount.to)} activities`:''}${(t.activitiesAdded||[]).length?`<small>+ ${esc(t.activitiesAdded.join(', '))}</small>`:''}${(t.activitiesRemoved||[]).length?`<small>− ${esc(t.activitiesRemoved.join(', '))}</small>`:''}</td></tr>`);
  const properties=(d.properties||[]).map(p=>`<tr><td><b>${esc(p.key)}</b><small>${esc(p.environment)}</small></td><td><em class="prod-tag">${esc(p.change)}</em></td><td>${p.secret?'<em class="chg-none">secret value hidden</em>':chgValue(p.from)}</td><td>${p.secret?'<em class="chg-none">secret value hidden</em>':chgValue(p.to)}</td></tr>`);
  const secrets=(d.secrets||[]).map(x=>`<tr><td>${esc(x.environment)}</td><td>${esc(x.added.join(', ')||'—')}</td><td>${esc(x.removed.join(', ')||'—')}</td></tr>`);
  const files=(d.files||[]).map(f=>`<tr><td><code>${esc(f.path)}</code></td><td>${esc(f.category)}</td><td><em class="prod-tag">${esc(f.change)}</em></td><td>${esc(f.sizeFrom??'—')} → ${esc(f.sizeTo??'—')} B</td></tr>`);
  const meta=Object.entries(d.metadata||{}).map(([k,v])=>`<tr><td><b>${esc(k)}</b></td><td>${chgValue(v.from)}</td><td>${chgValue(v.to)}</td></tr>`);
  const env=d.environments||{},libs=d.libraries||{};
  return `<div class="chg-diff"><p class="chg-plan-summary">${esc(d.from?.packageId)} → ${esc(d.to?.packageId)}: ${esc(s.tasksChanged||0)} task(s), ${esc(s.propertiesChanged||0)} propert${s.propertiesChanged===1?'y':'ies'}, ${esc(s.filesChanged||0)} file(s), ${esc(s.secretChanges||0)} secret change(s)${d.sameApplication===false?' <em class="prod-tag danger">different application</em>':''}</p>`
    +((env.added||[]).length||(env.removed||[]).length?`<p>Environments added: ${esc((env.added||[]).join(', ')||'—')} · removed: ${esc((env.removed||[]).join(', ')||'—')}</p>`:'')
    +((libs.added||[]).length||(libs.removed||[]).length||(libs.changed||[]).length?`<p>Libraries added: ${esc((libs.added||[]).join(', ')||'—')} · removed: ${esc((libs.removed||[]).join(', ')||'—')} · changed: ${esc((libs.changed||[]).join(', ')||'—')}</p>`:'')
    +(meta.length?chgTable(['Manifest field','From','To'],meta,''):'')
    +`<h3 class="chg-subtitle">Tasks</h3>`+chgTable(['Task','Change','Activities'],tasks,`No task changes (${d.unchangedTasks||0} unchanged).`)
    +`<h3 class="chg-subtitle">Profile properties</h3>`+chgTable(['Property','Change','From','To'],properties,'No property changes.')
    +(secrets.length?`<h3 class="chg-subtitle">Required secrets</h3>`+chgTable(['Environment','Added','Removed'],secrets,''):'')
    +`<h3 class="chg-subtitle">Files</h3>`+chgTable(['File','Category','Change','Size'],files,'No file changes.')+(d.fileLimitReached?'<p class="notice">Only the first 5,000 files of a package are compared.</p>':'')+`</div>`;
}
function chgRenderEnvironments(r){
  const envs=r.environments||[];const s=r.summary||{};
  const rows=(r.properties||[]).map(p=>`<tr class="${p.missingIn.length||p.blankIn.length?'chg-attention':''}"><td><b>${esc(p.key)}</b>${p.secret?'<small>secret</small>':''}${p.typeMismatch?'<small class="prod-bad">type differs</small>':''}${p.differs?'<small>values differ</small>':''}</td>${envs.map(e=>{const v=p.values[e];if(!v)return '<td><em class="prod-tag danger">missing</em></td>';if(p.secret)return `<td><em class="chg-none">value hidden</em><small>${esc(v.type)}</small></td>`;const blank=String(v.value??'').trim()==='';return `<td>${blank?'<em class="prod-tag danger">blank</em>':chgValue(v.value)}<small>${esc(v.type)}</small></td>`}).join('')}</tr>`);
  const deployments=(r.deployments||[]).map(d=>`<tr><td><b>${esc(d.application)}</b><small>${esc(d.environment)} · ${esc(d.dataPlaneId)}</small></td><td>${status(d.state)}</td><td>${esc((d.requiredSecrets||[]).join(', ')||'—')}</td><td>${(d.missingSecrets||[]).length?`<span class="prod-bad">${esc(d.missingSecrets.join(', '))}</span>`:'<span class="prod-ok">None</span>'}</td></tr>`);
  return `<p class="chg-plan-summary">${esc(s.properties||0)} properties · ${esc(s.missing||0)} missing somewhere · ${esc(s.blank||0)} blank · ${esc(s.differs||0)} differ · ${esc(s.typeMismatch||0)} type mismatch</p>`
    +chgTable(['Property',...envs],rows,'The profiles have no properties.')
    +`<h3 class="chg-subtitle">Deployments of this version</h3>`+chgTable(['Deployment','State','Required secrets','Missing secrets'],deployments,'No deployments of this version in these environments.');
}
function chgRenderDeploymentCompare(r){
  const properties=(r.properties||[]).map(p=>`<tr><td><b>${esc(p.key)}</b>${p.missingIn?`<small class="prod-bad">missing ${esc(p.missingIn)}</small>`:''}</td><td>${p.secret?'<em class="chg-none">value hidden</em>':chgValue(p.left)}</td><td>${p.secret?'<em class="chg-none">value hidden</em>':chgValue(p.right)}</td></tr>`);
  const names=r.secretNames||{};
  return `<p class="chg-plan-summary">${esc(r.left?.application)} · ${esc(r.left?.environment)} ⟷ ${esc(r.right?.application)} · ${esc(r.right?.environment)}</p>`+chgRenderStateChanges(r.changes)
    +`<h3 class="chg-subtitle">Profile properties that differ</h3>`+chgTable(['Property','Left','Right'],properties,'No property differences.')
    +`<p>Secrets configured only on the left: ${esc((names.onlyLeft||[]).join(', ')||'—')} · only on the right: ${esc((names.onlyRight||[]).join(', ')||'—')}</p>`;
}

// ------------------------------------------------------------------ dialogs
function chgChangeForm(prefill={}){
  const deployments=chgDeployments(),selected=prefill.deploymentIds||[];
  const deploymentChoices=deployments.map(d=>[d.id,chgDeploymentLabel(d)]);
  return field('Title',input('title',prefill.title||'','text','required maxlength="160"'))
    +`<div class="chg-grid">${field('Change ticket',input('ticket',prefill.ticket||'','text','maxlength="120" placeholder="CHG-1234"'),'Required for protected environments when the policy says so.')}${field('Risk',select('risk',[['low','Low'],['medium','Medium'],['high','High']],prefill.risk||'medium'))}</div>`
    +field('Action',select('action',CHG_ACTIONS,prefill.action||'restart'))
    +field('Deployments',checklist('deploymentIds',deploymentChoices,selected),'One action is planned per selected deployment, in this order. All must belong to one team.')
    +`<div class="chg-grid">${field('Package version (upgrade)',select('packageId',chgPackageOptions('Not needed for this action'),prefill.packageId?`${prefill.packageId}|${prefill.teamId||''}`:''))}${field('Revision (roll back)',input('revision',prefill.revision||'','number','min="1"'))}</div>`
    +`<div class="chg-grid">${field('Run at (your local time)',chgLocalInput('scheduledFor',prefill.scheduledFor),'Leave blank to execute on demand after approval.')}${field('Not after',chgLocalInput('notAfter',prefill.notAfter),'The change expires if it has not run by then.')}</div>`
    +checkbox('autoExecute','Execute automatically at the scheduled time once approved',prefill.autoExecute!==false)
    +checkbox('stopOnFailure','Stop at the first failed action',prefill.stopOnFailure!==false)
    +field('Release notes',`<textarea name="releaseNotes" rows="4" maxlength="8000">${esc(prefill.releaseNotes||'')}</textarea>`)
    +field('Rollback plan',`<textarea name="rollbackPlan" rows="2" maxlength="4000">${esc(prefill.rollbackPlan||'')}</textarea>`)
    +`<div class="chg-dry-run">${chgButton('Dry run','change-dry-run')}<span>Checks every action now (or at the scheduled time) without changing anything.</span></div><div class="chg-plan" aria-live="polite"></div>`;
}
function chgActionsFrom(form){
  const action=formValue(form,'action'),ids=formList(form,'deploymentIds');
  if(!ids.length)throw Error('Select at least one deployment');
  const [packageId]=chgSplitPackage(formValue(form,'packageId'));const revision=formNumber(form,'revision');
  if(action==='upgrade'&&!packageId)throw Error('Choose the package version to upgrade to');
  if(action==='revert'&&!revision)throw Error('Enter the revision to roll back to');
  return ids.map(deploymentId=>({deploymentId,action,...(action==='upgrade'?{packageId}:{}),...(action==='revert'?{revision}:{})}));
}
function chgPayloadFrom(form){
  return {title:formValue(form,'title'),ticket:formValue(form,'ticket'),risk:formValue(form,'risk'),actions:chgActionsFrom(form),
    scheduledFor:prodIso(formValue(form,'scheduledFor'))||null,notAfter:prodIso(formValue(form,'notAfter'))||null,
    autoExecute:formChecked(form,'autoExecute'),stopOnFailure:formChecked(form,'stopOnFailure'),releaseNotes:formValue(form,'releaseNotes'),rollbackPlan:formValue(form,'rollbackPlan')};
}
async function chgNewChange(prefill={}){
  const result=await prodDialog('New change request',chgChangeForm(prefill),{submit:'Submit change',wide:true,onSubmit:form=>prodJson('/api/change-control/requests',chgPayloadFrom(form))});
  if(result){toast(result.status==='APPROVED'?'Change created and approved by policy':'Change submitted for approval');chg.tab='changes';renderChangeControl();chgOpen(result.id)}
}
async function chgOpen(id){
  const c=await api(`/api/change-control/requests/${encodeURIComponent(id)}`);
  const manage=chgCanManage(),open=['PENDING_APPROVAL','APPROVED'].includes(c.status);
  const approvals=(c.approvals||[]).map(a=>`<li><b>${esc(a.decision==='approve'?'Approved':'Rejected')}</b> by ${esc(a.by?.name||'')} <time>${fmt(a.at)}</time>${a.comment?`<small>${esc(a.comment)}</small>`:''}</li>`).join('');
  const results=(c.results||[]).map(r=>`<tr><td>${esc(r.action)}</td><td>${esc((c.plan||[]).find(p=>p.deploymentId===r.deploymentId)?.application||r.deploymentId)}</td><td>${status(r.status)}</td><td>${esc(r.detail||'')}<small>${fmt(r.finishedAt)}</small></td></tr>`);
  const events=(c.history||[]).slice().reverse().map(h=>`<li><time>${fmt(h.time)}</time><b>${esc(h.event)}</b> ${esc(h.actor||'')}${h.detail?` — ${esc(h.detail)}`:''}</li>`).join('');
  const buttons=[c.canApprove?chgButton('Approve','change-approve',c.id,'primary')+chgButton('Reject','change-reject',c.id,'danger'):'',
    manage&&c.status==='APPROVED'?chgButton('Execute now','change-execute',c.id,'primary'):'',manage&&c.status==='APPROVED'&&chgTech()?chgButton('Emergency execute (override freeze)','change-emergency',c.id,'danger'):'',
    manage&&open?chgButton('Cancel change','change-cancel',c.id):'',chgButton('Re-check plan','change-replan',c.id)].join('');
  const body=prodDetail([['Status',status(c.status)],['Ticket',esc(c.ticket||'—')],['Risk',chgRisk(c.risk)],['Approvals',`${esc((c.approvals||[]).filter(a=>a.decision==='approve').length)} of ${esc(c.requiredApprovals)} required${c.protected?' (protected environment)':''}${c.allowSelfApproval?'':' · four-eyes'}`],
      ['Schedule',c.scheduledFor?`${fmt(c.scheduledFor)}${c.autoExecute?' · runs automatically':' · manual execution'}`:'On demand'],['Not after',c.notAfter?fmt(c.notAfter):'—'],['Requested',`${esc(c.requestedBy?.name||'')} · ${fmt(c.requestedAt)}`],
      ...(c.executedBy?[['Executed',`${esc(c.executedBy.name||'')} · ${fmt(c.executionStartedAt)} (${esc(c.trigger||'')})${c.emergencyOverride?` <em class="prod-tag danger">freeze override: ${esc(c.emergencyOverride)}</em>`:''}`]]:[])])
    +(buttons?`<div class="chg-actions" role="group" aria-label="Change actions">${buttons}</div>`:'')
    +(c.releaseNotes?`<h3 class="chg-subtitle">Release notes</h3><div class="chg-notes">${esc(c.releaseNotes)}</div>`:'')
    +(c.rollbackPlan?`<h3 class="chg-subtitle">Rollback plan</h3><div class="chg-notes">${esc(c.rollbackPlan)}</div>`:'')
    +`<h3 class="chg-subtitle">Plan (when submitted)</h3><div class="chg-plan" aria-live="polite">${chgRenderPlan(c.plan||[])}</div>`
    +(results.length?`<h3 class="chg-subtitle">Results</h3>`+chgTable(['Action','Deployment','Status','Detail'],results,''):'')
    +`<h3 class="chg-subtitle">Approvals</h3><ul class="prod-events">${approvals||'<li>No decisions yet.</li>'}</ul><h3 class="chg-subtitle">History</h3><ul class="prod-events">${events}</ul>`;
  await prodDialog(c.title||'Change request',body,{wide:true});
}
function chgCloseDialogOf(button){button?.closest('dialog')?.close()}
async function chgDecision(id,button,decision){
  const reject=decision==='reject';
  const result=await prodDialog(reject?'Reject change':'Approve change',field(reject?'Reason (required)':'Comment (optional)',`<textarea name="comment" rows="3" maxlength="2000" ${reject?'required minlength="3"':''}></textarea>`),
    {submit:reject?'Reject':'Approve',onSubmit:form=>prodJson(`/api/change-control/requests/${encodeURIComponent(id)}/${decision}`,{comment:formValue(form,'comment')})});
  if(result){chgCloseDialogOf(button);await chgAfter(`Change ${result.status==='APPROVED'?'approved':reject?'rejected':'approval recorded'}`);chgOpen(id)}
}
async function chgInboxDecision(index,approve){
  const item=(chg.inbox||[])[Number(index)];if(!item)return;
  const path=approve?item.approvePath:item.rejectPath;
  if(!CHG_INBOX_PATH.test(String(path||'')))throw Error('This item cannot be decided here');
  const label=approve?(item.type==='rollout'?'Promote':'Approve'):(item.rejectLabel||'Reject');
  const needsReason=!approve&&item.rejectNeedsReason;
  const body=`<p><b>${esc(item.title)}</b></p>${item.detail?`<p class="prod-muted">${esc(item.detail)}</p>`:''}`+field(needsReason?'Reason (required)':'Comment (optional)',`<textarea name="comment" rows="3" maxlength="2000" ${needsReason?'required minlength="3"':''}></textarea>`)
    +(item.type==='rollout'&&!approve?checkbox('rollback','Roll back the waves already upgraded',true):'');
  const result=await prodDialog(`${label}: ${CHG_INBOX_TYPES[item.type]||item.type}`,body,{submit:label,onSubmit:form=>{
    const payload={comment:formValue(form,'comment')};if(item.type==='rollout'&&!approve)payload.rollback=formChecked(form,'rollback');
    return api(path,{method:'POST',headers:{'Content-Type':'application/json',...(item.teamId&&!chgTech()?{'X-Mina-Team':item.teamId}:{})},body:JSON.stringify(payload)})}});
  if(result)await chgAfter(`${label}: ${item.title}`);
}
async function chgFreezeDialog(existing){
  const r=existing||{name:'',kind:'weekly',days:[4],start:'16:00',end:'08:00',environments:['production'],dataPlaneIds:[],reason:'',enabled:true};
  const planes=(state.dataPlanes||[]).map(p=>[p.id,p.name||p.id]);
  const body=field('Name',input('name',r.name,'text','required maxlength="120"'))+field('Type',select('kind',[['weekly','Weekly (recurring, UTC)'],['dates','Dated period']],r.kind))
    +`<fieldset class="prod-fieldset"><legend>Weekly</legend>${field('Days',checklist('days',CHG_DAYS.map((d,i)=>[String(i),d]),(r.days||[]).map(String)))}<div class="chg-grid">${field('From (UTC)',input('start',r.start||'16:00','time'))}${field('Until (UTC)',input('end',r.end||'08:00','time'),'00:00 to 00:00 is the whole day.')}${field('Until day',select('endDay',[['','Same day, or the next if earlier than From'],...CHG_DAYS.map((d,i)=>[String(i),d])],r.endDay==null?'':String(r.endDay)),'For a freeze over several days: Fri from 16:00 until Mon 08:00.')}</div></fieldset>`
    +`<fieldset class="prod-fieldset"><legend>Dated period</legend><div class="chg-grid">${field('Starts (your local time)',chgLocalInput('startsAt',r.startsAt))}${field('Ends (your local time)',chgLocalInput('endsAt',r.endsAt))}</div></fieldset>`
    +field('Environments (comma separated, blank for all)',input('environments',(r.environments||[]).join(', '),'text','maxlength="2000"'))
    +field('Machines (none selected = all)',checklist('dataPlaneIds',planes,r.dataPlaneIds||[]))
    +field('Reason',input('reason',r.reason||'','text','maxlength="1000"'))+checkbox('enabled','Enabled',r.enabled!==false);
  const result=await prodDialog(existing?'Edit freeze':'New freeze',body,{submit:existing?'Save':'Create',wide:true,onSubmit:form=>{
    const kind=formValue(form,'kind');
    const payload={name:formValue(form,'name'),kind,days:formList(form,'days').map(Number),start:formValue(form,'start')||'00:00',end:formValue(form,'end')||'00:00',endDay:kind==='weekly'&&formValue(form,'endDay')!==''?Number(formValue(form,'endDay')):null,
      startsAt:kind==='dates'?prodIso(formValue(form,'startsAt'))||null:null,endsAt:kind==='dates'?prodIso(formValue(form,'endsAt'))||null:null,
      environments:formValue(form,'environments').split(',').map(x=>x.trim()).filter(Boolean),dataPlaneIds:formList(form,'dataPlaneIds'),reason:formValue(form,'reason'),enabled:formChecked(form,'enabled')};
    return existing?prodJson(`/api/change-control/freeze-calendar/${encodeURIComponent(existing.id)}`,payload,'PUT'):prodJson('/api/change-control/freeze-calendar',payload)}});
  if(result)await chgAfter(existing?'Freeze saved':'Freeze created');
}

// ------------------------------------------------------------------ actions
const CHG_HANDLERS={
  async tab(id){chg.tab=id;renderChangeControl()},
  async refresh(){await chgLoad()},
  async 'change-new'(){await chgNewChange()},
  async 'change-open'(id){await chgOpen(id)},
  async 'change-dry-run'(_,button){
    const form=button.closest('form'),target=form.querySelector('.chg-plan');
    try{const plan=await prodJson('/api/change-control/plan',{actions:chgActionsFrom(form),scheduledFor:prodIso(formValue(form,'scheduledFor'))||null});target.innerHTML=chgRenderPlan(plan)}
    catch(error){target.innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
  },
  async 'inbox-approve'(index){await chgInboxDecision(index,true)},
  async 'inbox-reject'(index){await chgInboxDecision(index,false)},
  async 'change-approve'(id,button){await chgDecision(id,button,'approve')},
  async 'change-reject'(id,button){await chgDecision(id,button,'reject')},
  async 'change-execute'(id,button){
    const result=await prodDialog('Execute change','<p>The actions run now, in order, with your permissions. Each action is checked again first.</p>'+field('Comment (optional)',`<textarea name="comment" rows="2" maxlength="2000"></textarea>`),
      {submit:'Execute',onSubmit:form=>prodJson(`/api/change-control/requests/${encodeURIComponent(id)}/execute`,{comment:formValue(form,'comment')})});
    if(result){chgCloseDialogOf(button);await chgAfter(`Change ${String(result.status).toLowerCase().replace('_',' ')}`);chgOpen(id)}
  },
  async 'change-emergency'(id,button){
    const result=await prodDialog('Emergency execution','<p class="notice failure">Executes through any active change freeze. The override and its reason are written to the audit trail.</p>'+field('Reason (required)',`<textarea name="reason" rows="2" maxlength="500" required minlength="3"></textarea>`),
      {submit:'Execute through freeze',onSubmit:form=>prodJson(`/api/change-control/requests/${encodeURIComponent(id)}/execute`,{emergency:true,emergencyReason:formValue(form,'reason')})});
    if(result){chgCloseDialogOf(button);await chgAfter('Change executed with a freeze override');chgOpen(id)}
  },
  async 'change-cancel'(id,button){
    const result=await prodDialog('Cancel change',field('Reason (optional)',`<textarea name="comment" rows="2" maxlength="2000"></textarea>`),{submit:'Cancel change',onSubmit:form=>prodJson(`/api/change-control/requests/${encodeURIComponent(id)}/cancel`,{comment:formValue(form,'comment')})});
    if(result){chgCloseDialogOf(button);await chgAfter('Change cancelled')}
  },
  async 'change-replan'(id,button){
    const plan=await api(`/api/change-control/requests/${encodeURIComponent(id)}/plan`);
    const target=button.closest('dialog')?.querySelector('.chg-plan');if(target)target.innerHTML=chgRenderPlan(plan.actions);toast('Plan re-checked');
  },
  async 'freeze-new'(){await chgFreezeDialog(null)},
  async 'freeze-edit'(id){const rules=await api('/api/change-control/freeze-calendar');const rule=rules.find(r=>r.id===id);if(rule)await chgFreezeDialog(rule)},
  async 'freeze-delete'(id){const result=await prodDialog('Delete freeze','<p>The rule stops applying immediately. This is recorded in the audit trail.</p>',{submit:'Delete',onSubmit:()=>api(`/api/change-control/freeze-calendar/${encodeURIComponent(id)}`,{method:'DELETE'})});if(result)await chgAfter('Freeze deleted')},
  async 'release-diff'(revision){chg.release.from=revision;chg.release.to='current';chg.result.diff=await api(`/api/change-control/diff/revisions/${encodeURIComponent(chg.release.deploymentId)}`+prodQuery({from:revision,to:'current'}));await chgLoad();document.getElementById('chgRevisionDiff')?.scrollIntoView({block:'nearest'})},
  async 'release-rollback'(revision){
    const item=chgDeployments().find(d=>d.id===chg.release.deploymentId)||{};
    await chgNewChange({title:`Roll back ${item.application||''} ${item.environment||''} to revision ${revision}`.replace(/\s+/g,' ').trim(),action:'revert',revision,deploymentIds:[chg.release.deploymentId],risk:'medium'});
  },
};

async function chgSubmit(form){
  const kind=form.dataset.chgForm;
  if(kind==='changes'){chg.status=formValue(form,'status');return chgLoad()}
  if(kind==='release'){chg.release={deploymentId:formValue(form,'deploymentId'),from:'',to:'current'};chg.result.diff=null;return chgLoad()}
  if(kind==='revision-diff'){chg.release.from=formValue(form,'from');chg.release.to=formValue(form,'to');chg.result.diff=await api(`/api/change-control/diff/revisions/${encodeURIComponent(chg.release.deploymentId)}`+prodQuery({from:chg.release.from,to:chg.release.to}));return chgLoad()}
  if(kind==='compare-envs'){const [packageId,teamId]=chgSplitPackage(formValue(form,'packageId'));chg.compare.packageId=formValue(form,'packageId');chg.compare.environments=formValue(form,'environments');chg.result.envs=await api('/api/change-control/compare/environments'+prodQuery({packageId,teamId,environments:chg.compare.environments}));return chgLoad()}
  if(kind==='compare-versions'){const [from,teamId]=chgSplitPackage(formValue(form,'from'));const [to]=chgSplitPackage(formValue(form,'to'));chg.compare.from=formValue(form,'from');chg.compare.to=formValue(form,'to');chg.result.versions=await api('/api/change-control/diff/packages'+prodQuery({from,to,teamId}));return chgLoad()}
  if(kind==='compare-deployments'){chg.compare.left=formValue(form,'left');chg.compare.right=formValue(form,'right');chg.result.deployments=await api('/api/change-control/compare/deployments'+prodQuery({left:chg.compare.left,right:chg.compare.right}));return chgLoad()}
  if(kind==='policy'){
    const payload={protectedEnvironments:formValue(form,'protectedEnvironments').split(',').map(x=>x.trim()).filter(Boolean),requiredApprovals:formNumber(form,'requiredApprovals')??0,
      unprotectedApprovals:formNumber(form,'unprotectedApprovals')??0,allowSelfApproval:formChecked(form,'allowSelfApproval'),requireTicket:formChecked(form,'requireTicket'),
      ticketPattern:formValue(form,'ticketPattern'),enforceDirectChanges:formChecked(form,'enforceDirectChanges'),maxScheduleDays:formNumber(form,'maxScheduleDays')??90};
    await prodJson('/api/change-control/policy',payload,'PUT');return chgAfter('Policy saved');
  }
}

document.addEventListener('click',event=>{
  const button=event.target.closest('[data-chg]');if(!button||button.disabled)return;
  const handler=CHG_HANDLERS[button.dataset.chg];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target.closest('[data-chg-form]');if(!form)return;event.preventDefault();
  Promise.resolve(chgSubmit(form)).catch(error=>toast(error.message,true));
});
// Overview and the change list refresh while visible; never while a dialog is open.
setInterval(()=>{if(state.view==='changeControl'&&['overview','inbox','changes','calendar','conflicts'].includes(chg.tab)&&document.visibilityState==='visible'&&!document.querySelector('dialog[open]')&&!prodFilterEdited())chgLoad()},20000);

pageMeta.changeControl=['RUN & DELIVER','Change control','Approved, ticketed and scheduled deployment changes, freeze calendar, release history and rollback, and environment comparison.'];
const previousChangeControlRender=render;
render=function(){return state.view==='changeControl'?renderChangeControl():previousChangeControlRender()};
