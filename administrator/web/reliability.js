// Reliability console: application health scorecards, dependency map and change impact
// (blast radius), on-call schedules with escalation policies, and status pages per
// environment with notices and shared read-only links.
// API: /api/reliability/*. Every value from the API is rendered through esc(); actions use
// data-rel attributes and one delegated click handler (no inline script). Dialogs reuse
// prodDialog() and the form helpers from production.js (viewport-sized, scrollable body,
// actions always visible), so this file must load after production.js.
const rel={tab:'scorecards',serial:0,cache:{},score:{environment:'',grade:'',q:'',shown:25},deps:{environment:'',sharedOnly:false},impact:null,incidentStatus:'FIRING'};
// [id, label, Technology Team only]
const REL_TABS=[['scorecards','Health scorecards',false],['incidents','Incidents',true],['impact','Dependencies & impact',false],['oncall','On-call',false],['status','Status pages',false]];
function relTabs(){return REL_TABS.filter(([, ,tech])=>!tech||relTech())}
const REL_STATUS_LABEL={operational:'Operational',maintenance:'Maintenance',degraded:'Degraded','partial-outage':'Partial outage','major-outage':'Major outage',unknown:'No data'};
const REL_NOTICE_STATES=['investigating','identified','monitoring','scheduled','in-progress','resolved','completed'];
function relTech(){return state.session?.teamId==='technology-team'}
function relCanManage(){return relTech()||(state.session?.roles||[]).includes('Application Manager')}
function relButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-rel="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function relTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table rel-table"><thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function relGrade(value){const token=String(value||'N/A');return `<span class="rel-grade ${['A','B','C','D','F'].includes(token)?`g${token}`:''}">${esc(token)}</span>`}
function relScore(value){if(value==null)return '<span class="rel-muted">not scored</span>';const n=Math.max(0,Math.min(100,Number(value)||0));return `<span class="rel-score" role="img" aria-label="Score ${esc(n)} of 100"><i style="width:${n}%"></i><b>${esc(n)}</b></span>`}
function relStatus(value){const token=String(value||'unknown');return `<span class="rel-status ${Object.hasOwn(REL_STATUS_LABEL,token)?token:'unknown'}">${esc(REL_STATUS_LABEL[token]||token)}</span>`}
function relRisk(value){const token=String(value||'');return `<span class="rel-risk ${['LOW','MEDIUM','HIGH'].includes(token)?token.toLowerCase():''}">${esc(token||'n/a')}</span>`}
function relSeverity(value){const token=String(value||'info');return `<span class="dlv-severity ${['critical','warning','info'].includes(token)?token:''}">${esc(token)}</span>`}
function relTeam(id){return (state.teams||[]).find(x=>x.id===id)?.name||id||'—'}
function relBars(days){return (days||[]).length?`<div class="rel-bars" role="img" aria-label="Daily uptime">${days.map(d=>{const v=d.uptimePercent;const cls=v==null?'none':v>=99.5?'ok':v>=95?'warn':'bad';return `<i class="${cls}" title="${esc(`${d.date}: ${v==null?'no data':`${v} %`}`)}"></i>`}).join('')}</div>`:''}
function relLines(text){return String(text||'').split(/\r?\n/).map(x=>x.trim()).filter(Boolean)}
function relList(text){return String(text||'').split(',').map(x=>x.trim()).filter(Boolean)}

// ------------------------------------------------------------------- render
function renderReliability(){
  if(!relTabs().some(([id])=>id===rel.tab))rel.tab='scorecards';
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs" role="tablist" aria-label="Reliability">${relTabs().map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===rel.tab}" class="${id===rel.tab?'active':''}" data-rel="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="relPanel"><div class="empty">Loading…</div></div>`;
  relLoad();
}
async function relLoad(){
  const serial=++rel.serial,tab=rel.tab;
  try{let stats=null;const html=await REL_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===rel.serial&&state.view==='reliability'&&q('#relPanel')){if(stats)setStats(stats);q('#relPanel').innerHTML=html}}
  catch(error){if(serial===rel.serial&&q('#relPanel'))q('#relPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function relAfter(message){toast(message);await relLoad()}

function relFactors(factors){return (factors||[]).length?`<ul class="rel-factors">${factors.map(f=>`<li>${relSeverity(f.severity)} <b>−${esc(f.penalty)}</b> ${esc(f.detail)}<small>${esc(f.hint)}</small></li>`).join('')}</ul>`:'<span class="rel-muted">No findings</span>'}
function relImpactHtml(r){
  const brief=x=>`${esc(x.application||x.id)} <small>${esc(x.environment||'')} · ${esc(x.state||'')}</small>`;
  const shared=r.sharedEndpoints.map(e=>`<tr><td><code>${esc(e.key)}</code><small>${relStatus(e.status==='DOWN'?'major-outage':e.status==='DEGRADED'?'degraded':e.status==='UP'?'operational':'unknown')}</small></td><td>${e.alsoUsedBy.map(brief).join('<br>')||'—'}${e.otherTeamDeployments?`<small>+ ${esc(e.otherTeamDeployments)} deployment(s) of other teams</small>`:''}</td></tr>`);
  const list=(title,values)=>values.length?`<h3>${esc(title)}</h3><ul class="rel-plain">${values.join('')}</ul>`:'';
  return `<div class="rel-impact"><p>${relRisk(r.risk)} <b>${esc(r.subject)}</b> <small>${esc(r.action)}</small></p><ul class="rel-plain">${r.reasons.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`
    +list('Affected deployments',r.targets.map(x=>`<li>${brief(x)}</li>`).concat(r.hiddenTargets?[`<li>+ ${esc(r.hiddenTargets)} of other teams</li>`]:[]))
    +(shared.length?`<h3>Shared endpoints</h3>${relTable(['Endpoint','Also used by'],shared,'')}`:'')
    +list('Same machine',r.machines.map(m=>`<li>${esc(m.id)} <small>${esc(m.status||'')} · ${esc(m.otherRunningDeployments)} other running deployment(s)</small></li>`))
    +list('SLOs',r.slos.map(s=>`<li>${esc(s.name)} <small>${esc(s.status)}${s.errorBudget?` · ${esc(s.errorBudget.remainingPercent)} % budget left`:''}</small></li>`))
    +list('Firing alerts',r.firingAlerts.map(a=>`<li>${relSeverity(a.severity)} ${esc(a.ruleName)} <small>${esc(a.targetName||'')}</small></li>`))
    +list('Status pages',r.statusComponents.map(c=>`<li>${esc(c.page)} → ${esc(c.component)} ${relStatus(c.status)}</li>`))
    +list('API consumers with active keys',r.apiConsumers.map(c=>`<li>${esc(c.name||c.id)}</li>`))
    +list('Freezes and maintenance',[...r.freezes.map(f=>`<li>Freeze ${esc(f.name)} until ${esc(fmt(f.until))}</li>`),...r.maintenanceWindows.map(w=>`<li>Maintenance ${esc(w.name)} until ${esc(fmt(w.endsAt))}</li>`)])
    +(r.onCall?`<h3>On call if this breaks</h3><p>${esc(r.onCall.name)}: ${esc((r.onCall.firstLevel?.targets||[]).map(t=>t.onCall||t.name).join(', ')||'nobody')}</p>`:'')+'</div>';
}

// Every word must match; the list shows 25 at a time so that thousands of deployments stay usable.
function relScoreFind(cards,text){
  const words=String(text||'').toLowerCase().split(/\s+/).filter(Boolean);if(!words.length)return cards;
  return cards.filter(c=>{const value=[c.application,c.deploymentId,c.environment,c.dataPlaneId,c.state,c.health,c.note,...(c.factors||[]).map(x=>x.detail)].join(' ').toLowerCase();return words.every(word=>value.includes(word))});
}

const REL_RENDER={
  async scorecards(){
    const f=rel.score;
    const data=await api('/api/reliability/scorecards'+prodQuery({environment:f.environment,grade:f.grade}));rel.cache.scorecards=data;const s=data.summary;
    (this.setStats||setStats)([metric(s.average==null?'—':s.average,'AVERAGE SCORE'),metric(s.grades.A,'GRADE A'),metric(s.needsAttention,'NEEDS ATTENTION','Score below 75'),metric(s.scored,'SCORED','Running deployments')]);
    const environments=[...new Set((state.deployments||[]).map(d=>d.environment).filter(Boolean))].sort();
    const found=relScoreFind(data.scorecards,f.q),shown=found.slice(0,f.shown),left=found.length-shown.length;
    const filters=`<form class="dlv-filters" data-rel-score aria-label="Filter scorecards"><label>Search<input name="q" type="search" maxlength="200" value="${esc(f.q)}" placeholder="Application, machine, finding"></label><label>Environment${select('environment',[['','All'],...environments.map(e=>[e,e])],f.environment)}</label><label>Grade${select('grade',[['','All'],['A','A'],['B','B'],['C','C'],['D','D'],['F','F']],f.grade)}</label><button type="submit">Filter</button><span class="rops-found" role="status">${found.length===data.scorecards.length?`${found.length} deployments`:`${found.length} of ${data.scorecards.length} deployments`}</span></form>`;
    const more=left?`<div class="list-more"><span>Showing ${shown.length} of ${found.length}</span>${relButton(`Show ${Math.min(25,left)} more`,'score-more')}</div>`:'';
    const rows=shown.map(c=>`<tr><td>${relGrade(c.grade)}</td><td>${relScore(c.score)}</td><td><b>${esc(c.application||c.deploymentId)}</b><small>${esc(c.environment||'')} · ${esc(c.dataPlaneId||'')} · ${esc(c.state||'')}${c.health?` · ${esc(c.health)}`:''}</small></td><td>${c.note?`<span class="rel-muted">${esc(c.note)}</span>`:relFactors((c.factors||[]).slice(0,3))}</td><td class="prod-row-actions">${relButton('Details','score-details',c.deploymentId)}${relButton('Impact','impact-deployment',c.deploymentId)}</td></tr>`);
    return panel('Health scorecards','One score per running deployment (100 = nothing to fix). Penalties come from runtime health, firing alerts, SLO error budgets, failed jobs waiting for replay, runtime residue, drift, expiring certificates and secrets, unreachable endpoints and the last hour\'s error rate. Grades: A ≥ 90, B ≥ 75, C ≥ 60, D ≥ 40, F below.',
      filters+relTable(['Grade','Score','Deployment','Top findings','Actions'],rows,data.scorecards.length?'Nothing matches this search.':'No deployments.')+more,relButton('Refresh','refresh'));
  },

  async incidents(){
    const values=await api('/api/production/alert-incidents'+prodQuery({status:rel.incidentStatus,limit:300}));rel.cache.incidents=values;
    const firing=values.filter(i=>i.status==='FIRING');
    (this.setStats||setStats)([metric(firing.length,'FIRING'),metric(firing.filter(i=>!i.acknowledgedAt).length,'UNACKNOWLEDGED'),metric(firing.filter(i=>!i.assignee).length,'UNASSIGNED'),metric(values.length,'SHOWN')]);
    const filters=`<form class="dlv-filters" data-rel-incidents aria-label="Filter incidents"><label>Status${select('status',[['FIRING','Firing'],['RESOLVED','Resolved'],['','All']],rel.incidentStatus)}</label><button type="submit">Filter</button></form>`;
    const rows=values.map(i=>`<tr><td>${relSeverity(i.severity)} <b>${esc(i.ruleName)}</b><small>${esc(i.targetName||'')} · ${esc(i.metric||'')}</small></td><td>${status(i.status)}${i.silenced?' <em class="prod-tag">silenced</em>':''}${i.acknowledgedAt?`<small>ack ${esc(i.acknowledgedBy||'')}</small>`:''}</td><td>${i.assignee?esc(i.assignee):'<span class="rel-muted">unassigned</span>'}</td><td>${esc(fmt(i.startedAt))}${i.resolvedAt?`<small>resolved ${esc(fmt(i.resolvedAt))}${i.resolvedBy?` by ${esc(i.resolvedBy)}`:''}</small>`:''}</td><td>${esc((i.timeline||[]).length)}</td><td class="prod-row-actions">${relButton('Details','incident-view',i.id)}${relIncidentButtons(i)}</td></tr>`);
    return panel('Incidents','Alert rule incidents. Acknowledge stops repeats, escalation and on-call pages; assign an owner, keep a notes timeline, see what changed on the affected deployments in the hour before it fired, and resolve with the root cause. A breach that continues after a manual resolve opens a new incident.',
      filters+relTable(['Incident','Status','Assignee','When','Notes','Actions'],rows,'No incidents.'),relButton('Refresh','refresh'));
  },

  async impact(){
    const f=rel.deps;
    const data=await api('/api/reliability/dependencies'+prodQuery({environment:f.environment,sharedOnly:f.sharedOnly?'true':''}));rel.cache.deps=data;
    (this.setStats||setStats)([metric(data.count,'ENDPOINTS'),metric(data.shared,'SHARED','Used by 2+ deployments'),metric(data.down,'DOWN','Last endpoint check')]);
    const deployments=(state.deployments||[]).filter(d=>d.state!=='UNDEPLOYED');
    const environments=[...new Set(deployments.map(d=>d.environment).filter(Boolean))].sort();
    const analyse=`<form class="rel-analyse" data-rel-impact aria-label="Analyse a change"><label>What${select('kind',[['deployment','A deployment'],['release','A new version (release)'],...(relTech()?[['dataPlane','A machine outage']]:[])],'deployment')}</label><label>Deployment${select('deploymentId',deployments.map(d=>[d.id,`${d.application} · ${d.environment}`]),deployments[0]?.id||'')}</label><label>Action${select('action',[['deploy','Deploy / upgrade'],['stop','Stop'],['undeploy','Undeploy'],['outage','Outage']],'deploy')}</label><label>Package version<input name="packageId" maxlength="300" placeholder="orders:1.4.0"></label><label>Environment<input name="environment" maxlength="120" list="relEnvironments"><datalist id="relEnvironments">${environments.map(e=>`<option value="${esc(e)}">`).join('')}</datalist></label>${relTech()?`<label>Machine${select('dataPlaneId',(state.dataPlanes||[]).map(p=>[p.id,p.name||p.id]),'')}</label>`:''}<button type="submit" class="primary">Analyse</button></form><section id="relImpactResult" aria-live="polite">${rel.impact?relImpactHtml(rel.impact):''}</section>`;
    const filters=`<form class="dlv-filters" data-rel-deps aria-label="Filter dependencies"><label>Environment${select('environment',[['','All'],...environments.map(e=>[e,e])],f.environment)}</label>${checkbox('sharedOnly','Shared endpoints only',f.sharedOnly)}<button type="submit">Filter</button></form>`;
    const statusOf=e=>e.status==='DOWN'?'major-outage':e.status==='DEGRADED'?'degraded':e.status==='UP'?'operational':'unknown';
    const rows=data.endpoints.map(e=>`<tr><td><code>${esc(e.key)}</code><small>${esc((e.environments||[]).join(', '))}</small></td><td>${relStatus(statusOf(e))}<small>${esc(e.status)}${e.tlsDaysRemaining!=null?` · TLS ${esc(e.tlsDaysRemaining)} days`:''}</small></td><td>${esc(e.sharedBy)}</td><td>${e.usedBy.map(d=>`${esc(d.application||d.id)} <small>${esc(d.environment||'')} · ${esc(d.state||'')}</small>`).join('')}${e.otherTeamDeployments?`<small>+ ${esc(e.otherTeamDeployments)} deployment(s) of other teams</small>`:''}</td><td class="prod-row-actions">${relButton('If this is down','impact-endpoint',e.id)}</td></tr>`);
    return panel('Change impact','What is affected before you deploy, stop or undeploy an application, release a new version or take a machine down: shared endpoints, other applications on the machine, SLOs, firing alerts, status pages, API consumers, freezes and who is paged. Read-only; nothing is sent to the endpoints.',analyse)
      +panel('Dependency map','External endpoints (databases, brokers, HTTP services, file servers) taken from the deployed packages\' shared resources, with every deployment that uses them. Status is the last endpoint check (Insight hub → Endpoints).',
        filters+relTable(['Endpoint','Status','Used by','Deployments','Actions'],rows,'No endpoints found in the deployed packages.'),relButton('Refresh','refresh'));
  },

  async oncall(){
    const [data,pages]=await Promise.all([api('/api/reliability/oncall'),api('/api/reliability/oncall/pages?limit=50')]);rel.cache.oncall=data;
    (this.setStats||setStats)([metric(data.schedules.length,'SCHEDULES'),metric((data.policies||[]).length,'ESCALATION POLICIES'),metric(pages.length,'RECENT PAGES')]);
    const cards=data.schedules.map(s=>{const now=s.onCallNow||{};return `<article class="dlv-env rel-card"><h3>${esc(s.name)}</h3><p class="rel-now">${esc(now.name||'Nobody')}${now.override?' <small>(override)</small>':''}</p><dl><dt>Contact</dt><dd>${esc(now.contact||'—')}</dd><dt>Until</dt><dd>${esc(fmt(now.until))}</dd><dt>Rotation</dt><dd>${esc(s.members.map(m=>m.name).join(' → '))} · ${esc(s.shiftHours)} h shifts${s.timeZone?` · ${esc(s.timeZone)}`:''}</dd><dt>Team</dt><dd>${esc(relTeam(s.teamId))}</dd></dl><div class="actions">${relButton('Timeline','oncall-timeline',s.id)}${relButton('Calendar file','oncall-calendar',s.id)}${relCanManage()&&(relTech()||s.teamId===state.session?.teamId)?relButton('Page now','oncall-page',s.id):''}${relTech()?relButton('Edit','oncall-edit',s.id)+relButton('Delete','oncall-delete',s.id,'danger'):''}</div></article>`});
    const policies=(data.policies||[]).map(p=>`<tr><td><b>${esc(p.name)}</b><small>priority ${esc(p.priority)}${p.enabled?'':' · disabled'}</small></td><td>${esc([(p.severities||[]).join('/')||'any severity',(p.environments||[]).join(', ')||'any environment',(p.teamIds||[]).map(relTeam).join(', ')||'any team'].join(' · '))}</td><td>${(p.levelsNow||[]).map(l=>`<div>L${esc(l.level)} +${esc(l.afterMinutes)} min: ${esc(l.targets.map(t=>t.type==='schedule'?`${t.onCall||'nobody'} (${t.name})`:t.name).join(', '))}</div>`).join('')}${p.repeatLastLevelMinutes?`<small>repeats every ${esc(p.repeatLastLevelMinutes)} min</small>`:''}</td><td class="prod-row-actions">${relButton('Edit','policy-edit',p.id)}${relButton('Delete','policy-delete',p.id,'danger')}</td></tr>`);
    const pageRows=pages.map(p=>`<tr><td>${esc(fmt(p.at))}</td><td>${relSeverity(p.severity)} ${esc(p.ruleName||p.message||'')}<small>${esc(p.targetName||'')}${p.source==='manual'?` · by ${esc(p.by||'')}`:''}</small></td><td>${p.level?`L${esc(p.level)}${p.repeat?` (repeat ${esc(p.repeat)})`:''}`:'manual'}</td><td>${esc((p.targets||[]).map(t=>t.onCall||t.name).join(', '))}</td><td>${p.suppressed?'<span class="rel-muted">suppressed</span>':`${esc((p.deliveryIds||[]).length)} delivery(ies)`}${p.note?`<small>${esc(p.note)}</small>`:''}</td></tr>`);
    return panel('On call now','People rotate through fixed shifts; overrides cover holidays and swaps. Members are paged through notification channels (Rollouts & alerting → Notification channels).',
        `<div class="dlv-envs">${cards.join('')||'<div class="empty">No on-call schedules yet.</div>'}</div>`,relTech()?relButton('New schedule','oncall-new','','primary'):'')
      +(relTech()?panel('Escalation policies','Firing alert incidents are matched to the first policy (lowest priority number) by severity, environment, team and rule. Each level pages its targets after the given minutes until the incident is acknowledged (Rollouts & alerting → Alerts) or resolves. Maintenance windows that suppress alerts suppress pages.',
        relTable(['Policy','Matches','Levels (who now)','Actions'],policies,'No escalation policies: incidents only notify the alert rule\'s channels.'),relButton('New policy','policy-new','','primary')+relButton('Test routing','oncall-route')):'')
      +panel('Recent pages','Escalation pages and manual pages.',relTable(['Time','Incident','Level','Paged','Delivery'],pageRows,'No pages yet.'),relButton('Refresh','refresh'));
  },

  async status(){
    const values=await api('/api/reliability/status-pages');rel.cache.status=values;
    (this.setStats||setStats)([metric(values.length,'STATUS PAGES'),metric(values.filter(p=>!['operational','unknown'].includes(p.status)).length,'NOT OPERATIONAL'),metric(values.reduce((n,p)=>n+p.openNotices,0),'OPEN NOTICES'),metric(values.filter(p=>p.publicLink).length,'SHARED')]);
    const rows=values.map(p=>`<tr><td><b>${esc(p.name)}</b><small>${esc(p.environment)}${p.teamId?` · ${esc(relTeam(p.teamId))}`:''}</small></td><td>${relStatus(p.status)}</td><td>${esc(p.componentCount)}${p.components?.length?'':' <small>automatic</small>'}</td><td>${esc(p.openNotices)}</td><td>${p.publicLink?'Shared link active':'<span class="rel-muted">private</span>'}</td><td class="prod-row-actions">${relButton('View','status-view',p.id)}${relCanManage()?relButton('Post notice','status-notice',p.id)+relButton('Edit','status-edit',p.id)+relButton(p.publicLink?'Rotate link':'Share link','status-share',p.id)+(p.publicLink?relButton('Revoke link','status-unshare',p.id):'')+relButton('Delete','status-delete',p.id,'danger'):''}</td></tr>`);
    return panel('Status pages','Component status per environment for business users: derived from the deployments (healthy, degraded, outage, under maintenance) and raised by your notices. A shared link shows component names, status, 90-day uptime and notices only, without a Control Plane credential.',
      relTable(['Page','Status','Components','Open notices','Sharing','Actions'],rows,'No status pages yet.'),(relCanManage()?relButton('New status page','status-new','','primary'):'')+relButton('Refresh','refresh'));
  },
};

// ------------------------------------------------------------------ dialogs
function relScoreDetails(c){
  const history=(c.history||[]).map(h=>`<i title="${esc(`${h.date}: lowest ${h.min}, last ${h.last}`)}" style="--value:${Math.max(2,Number(h.min)||0)}%"></i>`).join('');
  return `<dl class="dlv-facts"><dt>Score</dt><dd>${relScore(c.score)} ${relGrade(c.grade)}</dd><dt>Deployment</dt><dd>${esc(c.application)} · ${esc(c.environment)}</dd><dt>Version</dt><dd>${esc(c.packageId||'—')}</dd><dt>Machine</dt><dd>${esc(c.dataPlaneId||'—')}</dd><dt>State / health</dt><dd>${esc(c.state)} / ${esc(c.health||'—')}</dd><dt>Evaluated</dt><dd>${esc(fmt(c.evaluatedAt))}</dd></dl><h3>Findings</h3>${relFactors(c.factors)}${history?`<h3>Lowest daily score</h3><div class="dlv-chart" role="img" aria-label="Daily lowest score">${history}</div>`:''}`;
}
function relScheduleForm(s={}){
  const channels=rel.cache.channels||[];
  const members=(s.members||[]).map(m=>[m.name,(channels.find(c=>c.id===m.channelId)||{}).name||m.channelId||'',m.contact||''].join(' | ').replace(/( \| )+$/,'')).join('\n');
  const overrides=(s.overrides||[]).map(o=>[o.name,o.startsAt,o.endsAt,(channels.find(c=>c.id===o.channelId)||{}).name||o.channelId||''].join(' | ')).join('\n');
  const start=s.startsAt?prodLocal(new Date(s.startsAt)):prodLocal(new Date());
  return field('Name',`<input name="name" required maxlength="160" value="${esc(s.name||'')}">`)
    +field('Team',select('teamId',(state.teams||[]).filter(t=>t.status==='ACTIVE').map(t=>[t.id,t.name]),s.teamId||'technology-team'),'Delivery teams see schedules of their own team and the Technology Team.')
    +field('First shift starts',`<input name="startsAt" type="datetime-local" required value="${esc(start)}">`)
    +field('Shift length (hours)',`<input name="shiftHours" type="number" min="1" max="744" required value="${esc(s.shiftHours||168)}">`,'168 = weekly, 24 = daily, 12 = follow-the-sun.')
    +field('Time zone of the handover',`<input name="timeZone" maxlength="64" placeholder="Europe/Berlin" value="${esc(s.timeZone||'')}">`,'With a name such as Europe/Berlin the handover stays at the same clock time when daylight saving time starts or ends. Blank: always the same number of hours.')
    +field('Members (rotation order)',`<textarea name="members" rows="5" required placeholder="Alice | Alice e-mail | +1 555 0100">${esc(members)}</textarea>`,'One per line: name | notification channel name | contact (channel and contact optional).')
    +field('Overrides',`<textarea name="overrides" rows="3" placeholder="Carol | 2027-01-02T08:00:00Z | 2027-01-03T08:00:00Z | Carol e-mail">${esc(overrides)}</textarea>`,'One per line: name | start (ISO with timezone) | end | channel name.')
    +`<p class="rel-muted">Channels: ${esc(channels.map(c=>c.name).join(', ')||'none yet')}</p>`;
}
function relChannelId(text){const value=String(text||'').trim();if(!value)return null;const channels=rel.cache.channels||[];const found=channels.find(c=>c.id===value||c.name===value);if(!found)throw Error(`Unknown notification channel: ${value}`);return found.id}
function relSchedulePayload(form){
  const members=relLines(formValue(form,'members')).map(line=>{const [name,channel,contact]=line.split('|').map(x=>x.trim());return {name,channelId:relChannelId(channel),contact:contact||''}});
  const overrides=relLines(formValue(form,'overrides')).map(line=>{const [name,startsAt,endsAt,channel]=line.split('|').map(x=>x.trim());return {name,startsAt,endsAt,channelId:relChannelId(channel)}});
  return {name:formValue(form,'name'),teamId:formValue(form,'teamId'),startsAt:prodIso(formValue(form,'startsAt')),shiftHours:formNumber(form,'shiftHours'),timeZone:formValue(form,'timeZone'),members,overrides};
}
// Values the forms do not show (set through the API) survive an edit.
function relKeepSchedule(before,payload){
  const contact=o=>(before.overrides||[]).find(x=>x.name===o.name&&x.startsAt===o.startsAt)?.contact||'';
  return {...payload,description:before.description||'',overrides:payload.overrides.map(o=>({...o,contact:contact(o)}))};
}
function relKeepPage(before,payload){
  const description=c=>(before.components||[]).find(x=>x.name===c.name)?.description||'';
  return {...payload,components:payload.components.map(c=>({...c,description:description(c)}))};
}
function relPolicyForm(p={}){
  const schedules=rel.cache.oncall?.schedules||[],channels=rel.cache.channels||[];
  const name=t=>t.type==='schedule'?`schedule:${(schedules.find(s=>s.id===t.id)||{}).name||t.id}`:`channel:${(channels.find(c=>c.id===t.id)||{}).name||t.id}`;
  const levels=(p.levels||[]).map(l=>`${l.afterMinutes}: ${l.targets.map(name).join(', ')}`).join('\n');
  return field('Name',`<input name="name" required maxlength="160" value="${esc(p.name||'')}">`)
    +field('Priority',`<input name="priority" type="number" min="0" max="1000" value="${esc(p.priority??100)}">`,'Lower numbers are matched first.')
    +field('Severities',checklist('severities',[['critical','critical'],['warning','warning'],['info','info']],p.severities||[]),'None selected = any severity.')
    +field('Environments',`<input name="environments" maxlength="2000" value="${esc((p.environments||[]).join(', '))}" placeholder="production, pre-production">`,'Comma separated; blank = any.')
    +field('Teams',`<input name="teamIds" maxlength="2000" value="${esc((p.teamIds||[]).join(', '))}" placeholder="technology-team">`,'Team ids, comma separated; blank = any.')
    +field('Levels',`<textarea name="levels" rows="4" required placeholder="0: schedule:Primary&#10;15: schedule:Secondary, channel:Ops e-mail">${esc(levels)}</textarea>`,'One per line: minutes after firing: schedule:<name> or channel:<name>, comma separated.')
    +field('Repeat last level every (minutes)',`<input name="repeatLastLevelMinutes" type="number" min="0" max="1440" value="${esc(p.repeatLastLevelMinutes||0)}">`,'0 = page once per level.')
    +checkbox('enabled','Enabled',p.enabled!==false)
    +`<p class="rel-muted">Schedules: ${esc(schedules.map(s=>s.name).join(', ')||'none')} · Channels: ${esc(channels.map(c=>c.name).join(', ')||'none')}</p>`;
}
function relPolicyPayload(form){
  const schedules=rel.cache.oncall?.schedules||[];
  const target=text=>{const [type,...rest]=text.split(':');const value=rest.join(':').trim();const kind=type.trim().toLowerCase();
    if(kind==='schedule'){const found=schedules.find(s=>s.id===value||s.name===value);if(!found)throw Error(`Unknown schedule: ${value}`);return {type:'schedule',id:found.id}}
    if(kind==='channel')return {type:'channel',id:relChannelId(value)};throw Error(`Use schedule:<name> or channel:<name>, not "${text}"`)};
  const levels=relLines(formValue(form,'levels')).map(line=>{const index=line.indexOf(':');if(index<0)throw Error(`Missing minutes in "${line}"`);return {afterMinutes:Number(line.slice(0,index).trim())||0,targets:relList(line.slice(index+1)).map(target)}});
  return {name:formValue(form,'name'),priority:formNumber(form,'priority')??100,severities:formList(form,'severities'),environments:relList(formValue(form,'environments')),
    teamIds:relList(formValue(form,'teamIds')),levels,repeatLastLevelMinutes:formNumber(form,'repeatLastLevelMinutes')||0,enabled:formChecked(form,'enabled')};
}
function relPageForm(p={}){
  const components=(p.components||[]).map(c=>`${c.name}: ${(c.applications||[]).join(', ')}`).join('\n');
  return field('Name',`<input name="name" required maxlength="160" value="${esc(p.name||'')}">`)
    +field('Environment',`<input name="environment" required maxlength="120" value="${esc(p.environment||'')}">`)
    +(relTech()?field('Team',select('teamId',[['','All teams'],...(state.teams||[]).filter(t=>t.status==='ACTIVE').map(t=>[t.id,t.name])],p.teamId||''),'Limit the page to one team\'s applications.'):'')
    +field('Description',`<input name="description" maxlength="1000" value="${esc(p.description||'')}">`)
    +field('Components',`<textarea name="components" rows="5" placeholder="Order intake: Orders, order-validation">${esc(components)}</textarea>`,'One per line: component name: applications (name, id or package artifact). Blank = one component per application in the environment.');
}
function relPagePayload(form){
  const components=relLines(formValue(form,'components')).map(line=>{const index=line.indexOf(':');if(index<0)throw Error(`Use "component: applications" in "${line}"`);return {name:line.slice(0,index).trim(),applications:relList(line.slice(index+1))}});
  const payload={name:formValue(form,'name'),environment:formValue(form,'environment'),description:formValue(form,'description'),components};
  if(relTech())payload.teamId=formValue(form,'teamId')||null;return payload;
}
function relStatusView(v){
  const components=v.components.map(c=>`<article class="rel-component"><div class="rel-row"><b>${esc(c.name)}</b>${relStatus(c.status)}</div>${c.description?`<small>${esc(c.description)}</small>`:''}${relBars(c.days)}<small>${c.uptimePercent==null?'no uptime data yet':`${esc(c.uptimePercent)} % uptime (30 days)`} · ${esc(c.deployments.map(d=>`${d.application} (${d.state}, ${REL_STATUS_LABEL[d.status]||d.status})`).join(', ')||'no deployment')}</small></article>`).join('');
  const notices=(v.notices||[]).map(n=>`<article class="rel-component"><div class="rel-row"><b>${esc(n.title)}</b><span>${esc(n.impact)} · ${esc(n.status)}</span></div><ul class="dlv-events">${(n.updates||[]).slice().reverse().map(u=>`<li><small>${esc(fmt(u.at))} · ${esc(u.status)} · ${esc(u.by||'')}</small>${esc(u.message||'')}</li>`).join('')}</ul>${relCanManage()&&!['resolved','completed'].includes(n.status)?relButton('Add update','notice-update',`${v.id}|${n.id}`):''}</article>`).join('');
  return `<p>${relStatus(v.status)} <small>${esc(v.environment)} · evaluated ${esc(fmt(v.evaluatedAt))}</small></p>${v.description?`<p>${esc(v.description)}</p>`:''}<h3>Components</h3>${components||'<div class="empty">No components.</div>'}<h3>Notices (30 days)</h3>${notices||'<div class="empty">No notices.</div>'}`;
}
function relIncidentButtons(i){
  if(i.status!=='FIRING')return relButton('Add note','incident-note',i.id);
  return (i.acknowledgedAt?'':relButton('Acknowledge','incident-ack',i.id))+relButton(i.assignee?'Reassign':'Assign','incident-assign',i.id)+relButton('Add note','incident-note',i.id)+relButton('Resolve','incident-resolve',i.id,'primary');
}
function relIncidentView(i,changes){
  const timeline=(i.timeline||[]).slice().reverse().map(t=>`<li><small>${esc(fmt(t.at))} · ${esc(t.kind)} · ${esc(t.by||'')}</small>${esc(t.text||'')}</li>`).join('');
  const changeRows=(changes?.changes||[]).map(c=>`<tr><td>${esc(fmt(c.time))}</td><td><b>${esc(c.action)}</b><small>${esc(c.source)}${c.revision?` · revision ${esc(c.revision)}`:''}${c.outcome&&c.outcome!=='success'?` · ${esc(c.outcome)}`:''}</small></td><td>${esc(c.application||c.target||'')}</td><td>${esc(c.actor||'')}</td><td>${esc(c.detail||'')}</td></tr>`);
  return `<dl class="dlv-facts"><dt>Status</dt><dd>${status(i.status)} ${relSeverity(i.severity)}</dd><dt>Rule</dt><dd>${esc(i.ruleName)} <small>${esc(i.metric||'')} ${esc(i.operator||'')} ${esc(i.threshold??'')}</small></dd><dt>Target</dt><dd>${esc(i.targetName||i.targetId||'')}</dd><dt>Value</dt><dd>last ${esc(i.lastValue??'—')} · peak ${esc(i.peakValue??'—')}</dd><dt>Started</dt><dd>${esc(fmt(i.startedAt))}</dd><dt>Assignee</dt><dd>${esc(i.assignee||'—')}${i.assignedBy?` <small>by ${esc(i.assignedBy)}</small>`:''}</dd><dt>Acknowledged</dt><dd>${i.acknowledgedAt?`${esc(fmt(i.acknowledgedAt))} by ${esc(i.acknowledgedBy||'')}`:'—'}</dd>${i.resolvedAt?`<dt>Resolved</dt><dd>${esc(fmt(i.resolvedAt))}${i.resolvedBy?` by ${esc(i.resolvedBy)}`:''} <small>${esc(i.resolution||'')}</small></dd>`:''}${i.rootCause?`<dt>Root cause</dt><dd>${esc(i.rootCause)}</dd>`:''}</dl>`
    +`<div class="rel-incident-actions" role="group" aria-label="Incident actions">${relIncidentButtons(i)}</div>`
    +`<h3>Timeline</h3>${timeline?`<ul class="dlv-events">${timeline}</ul>`:'<div class="empty">No notes yet.</div>'}`
    +`<h3>What changed in the hour before it fired</h3>${changes?`<p class="rel-muted">${esc((changes.deployments||[]).map(d=>d.application).join(', ')||'No deployment in scope')}${changes.dataPlaneId?` · machine ${esc(changes.dataPlaneId)}`:''} · ${esc(fmt(changes.since))} – ${esc(fmt(changes.until))}</p>`+relTable(['Time','Change','Deployment','By','Detail'],changeRows,'No audited changes or revisions in that hour.'):'<div class="empty">Not available.</div>'}`;
}
function relCloseDialogOf(button){button?.closest?.('dialog')?.close()}
async function relIncidentAction(id,button,title,body,submit,path,payload,message){
  const r=await prodDialog(title,body,{submit,onSubmit:form=>prodJson(`/api/production/alert-incidents/${encodeURIComponent(id)}/${path}`,payload(form))});
  if(r){relCloseDialogOf(button);await relAfter(message)}
  return r;
}
async function relChannels(){if(!relTech()){rel.cache.channels=[];return []}const values=await api('/api/production/notification-channels');rel.cache.channels=values;return values}

const REL_ACTIONS={
  async tab(id){rel.tab=id;renderReliability()},
  async refresh(){await relLoad()},
  async 'incident-view'(id){
    const [i,changes]=await Promise.all([api(`/api/production/alert-incidents/${encodeURIComponent(id)}`),api(`/api/production/alert-incidents/${encodeURIComponent(id)}/changes`).catch(()=>null)]);
    await prodDialog(`Incident: ${i.ruleName||id}`,relIncidentView(i,changes),{wide:true});
  },
  async 'incident-ack'(id,button){await relIncidentAction(id,button,'Acknowledge incident',field('Comment (optional)','<textarea name="comment" rows="2" maxlength="1000"></textarea>'),'Acknowledge','acknowledge',form=>({comment:formValue(form,'comment')}),'Incident acknowledged')},
  async 'incident-assign'(id,button){
    const i=(rel.cache.incidents||[]).find(x=>x.id===id)||{};
    await relIncidentAction(id,button,'Assign incident',field('Assignee',`<input name="assignee" maxlength="200" value="${esc(i.assignee||'')}" placeholder="Name of the person who owns it">`,'Leave empty to unassign.')+field('Comment (optional)','<textarea name="comment" rows="2" maxlength="1000"></textarea>'),'Assign','assign',form=>({assignee:formValue(form,'assignee'),comment:formValue(form,'comment')}),'Incident assigned');
  },
  async 'incident-note'(id,button){await relIncidentAction(id,button,'Add a note',field('Note','<textarea name="text" rows="4" required maxlength="2000"></textarea>','Notes are appended to the timeline and cannot be edited.'),'Add note','notes',form=>({text:formValue(form,'text')}),'Note added')},
  async 'incident-resolve'(id,button){await relIncidentAction(id,button,'Resolve incident',field('Root cause (required)','<textarea name="rootCause" rows="4" required minlength="3" maxlength="4000"></textarea>')+field('Comment (optional)','<textarea name="comment" rows="2" maxlength="1000"></textarea>')+'<p class="rel-muted">If the rule still breaches, the next evaluation opens a new incident.</p>','Resolve','resolve',form=>({rootCause:formValue(form,'rootCause'),comment:formValue(form,'comment')}),'Incident resolved')},
  async 'score-more'(){rel.score.shown+=25;await relLoad()},
  async 'score-details'(id){const c=await api(`/api/reliability/scorecards/${encodeURIComponent(id)}`);await prodDialog(`Scorecard: ${c.application||id}`,relScoreDetails(c),{wide:true})},
  async 'impact-deployment'(id){const r=await prodJson('/api/reliability/impact',{deploymentId:id,action:'deploy'});await prodDialog('Change impact',relImpactHtml(r),{wide:true})},
  async 'impact-endpoint'(id){const r=await prodJson('/api/reliability/impact',{endpointId:id});await prodDialog('Endpoint outage impact',relImpactHtml(r),{wide:true})},
  async 'oncall-new'(){await relChannels();const r=await prodDialog('New on-call schedule',relScheduleForm(),{submit:'Create',wide:true,onSubmit:form=>prodJson('/api/reliability/oncall/schedules',relSchedulePayload(form))});if(r)await relAfter('Schedule created')},
  async 'oncall-edit'(id){await relChannels();const s=(rel.cache.oncall?.schedules||[]).find(x=>x.id===id);if(!s)return;const r=await prodDialog(`Edit ${s.name}`,relScheduleForm(s),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/reliability/oncall/schedules/${encodeURIComponent(id)}`,relKeepSchedule(s,relSchedulePayload(form)),'PUT')});if(r)await relAfter('Schedule saved')},
  async 'oncall-delete'(id){if(!confirm('Delete this on-call schedule?'))return;await api(`/api/reliability/oncall/schedules/${encodeURIComponent(id)}`,{method:'DELETE'});await relAfter('Schedule deleted')},
  async 'oncall-timeline'(id){const r=await api(`/api/reliability/oncall/schedules/${encodeURIComponent(id)}/timeline?days=28`);await prodDialog('On-call timeline (28 days)',relTable(['From','Until','On call','Contact'],r.shifts.map(s=>`<tr><td>${esc(fmt(s.since))}</td><td>${esc(fmt(s.until))}</td><td>${esc(s.name)}${s.override?' <small>override</small>':''}</td><td>${esc(s.contact||'—')}</td></tr>`),'No shifts.'),{wide:true})},
  async 'oncall-calendar'(id){await prodDownload(`/api/reliability/oncall/schedules/${encodeURIComponent(id)}/calendar?days=90`,'on-call.ics')},
  async 'oncall-page'(id){const body=field('Message','<textarea name="message" rows="3" required maxlength="1000"></textarea>')+field('Severity',select('severity',[['warning','warning'],['critical','critical'],['info','info']],'warning'));const r=await prodDialog('Page the person on call',body,{submit:'Page',onSubmit:form=>prodJson(`/api/reliability/oncall/schedules/${encodeURIComponent(id)}/page`,{message:formValue(form,'message'),severity:formValue(form,'severity')})});if(r)await relAfter(r.deliveryIds.length?`Paged ${r.targets[0].onCall}`:r.note)},
  async 'policy-new'(){await relChannels();const r=await prodDialog('New escalation policy',relPolicyForm(),{submit:'Create',wide:true,onSubmit:form=>prodJson('/api/reliability/oncall/policies',relPolicyPayload(form))});if(r)await relAfter('Policy created')},
  async 'policy-edit'(id){await relChannels();const p=(rel.cache.oncall?.policies||[]).find(x=>x.id===id);if(!p)return;const r=await prodDialog(`Edit ${p.name}`,relPolicyForm(p),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/reliability/oncall/policies/${encodeURIComponent(id)}`,{...relPolicyPayload(form),ruleIds:p.ruleIds||[],description:p.description||''},'PUT')});if(r)await relAfter('Policy saved')},
  async 'policy-delete'(id){if(!confirm('Delete this escalation policy?'))return;await api(`/api/reliability/oncall/policies/${encodeURIComponent(id)}`,{method:'DELETE'});await relAfter('Policy deleted')},
  async 'oncall-route'(){
    const body=field('Severity',select('severity',[['critical','critical'],['warning','warning'],['info','info']],'critical'))+field('Environment','<input name="environment" maxlength="120">')+field('Team id','<input name="teamId" maxlength="160" placeholder="technology-team">')+'<section class="rel-route" aria-live="polite"></section>';
    await prodDialog('Test incident routing',body,{submit:'Show route',onSubmit:async form=>{const r=await prodJson('/api/reliability/oncall/route',{severity:formValue(form,'severity'),environment:formValue(form,'environment')||null,teamId:formValue(form,'teamId')||null});
      form.querySelector('.rel-route').innerHTML=r.policy?`<p><b>${esc(r.policy.name)}</b></p><ul class="rel-plain">${r.levels.map(l=>`<li>L${esc(l.level)} +${esc(l.afterMinutes)} min: ${esc(l.targets.map(t=>t.type==='schedule'?`${t.onCall||'nobody'} (${t.name})`:t.name).join(', '))}</li>`).join('')}</ul>`:'<p class="notice">No policy matches: only the alert rule\'s channels are notified.</p>';throw Error('Nothing was sent.')}});
  },
  async 'status-new'(){const r=await prodDialog('New status page',relPageForm(),{submit:'Create',wide:true,onSubmit:form=>prodJson('/api/reliability/status-pages',relPagePayload(form))});if(r)await relAfter('Status page created')},
  async 'status-edit'(id){const p=(rel.cache.status||[]).find(x=>x.id===id);if(!p)return;const r=await prodDialog(`Edit ${p.name}`,relPageForm(p),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/reliability/status-pages/${encodeURIComponent(id)}`,relKeepPage(p,relPagePayload(form)),'PUT')});if(r)await relAfter('Status page saved')},
  async 'status-delete'(id){if(!confirm('Delete this status page and its notices? A shared link stops working.'))return;await api(`/api/reliability/status-pages/${encodeURIComponent(id)}`,{method:'DELETE'});await relAfter('Status page deleted')},
  async 'status-view'(id){const v=await api(`/api/reliability/status-pages/${encodeURIComponent(id)}`);await prodDialog(`Status: ${v.name}`,relStatusView(v),{wide:true})},
  async 'status-notice'(id){
    const p=(rel.cache.status||[]).find(x=>x.id===id);const view=await api(`/api/reliability/status-pages/${encodeURIComponent(id)}`);
    const body=field('Title','<input name="title" required maxlength="200">')+field('Impact',select('impact',[['minor','Minor (degraded)'],['major','Major (partial outage)'],['critical','Critical (major outage)'],['maintenance','Maintenance'],['none','None (information)']],'minor'))
      +field('Status',select('status',REL_NOTICE_STATES.map(s=>[s,s]),'investigating'))+field('Message','<textarea name="message" rows="4" maxlength="2000"></textarea>')
      +field('Components',checklist('components',view.components.map(c=>[c.name,c.name])),'None selected = every component.');
    const r=await prodDialog(`Post notice on ${p?.name||view.name}`,body,{submit:'Post',wide:true,onSubmit:form=>prodJson(`/api/reliability/status-pages/${encodeURIComponent(id)}/notices`,{title:formValue(form,'title'),impact:formValue(form,'impact'),status:formValue(form,'status'),message:formValue(form,'message'),components:formList(form,'components')})});
    if(r)await relAfter('Notice posted');
  },
  async 'notice-update'(value){
    const [pageId,noticeId]=String(value).split('|');
    const body=field('Status',select('status',REL_NOTICE_STATES.map(s=>[s,s]),'monitoring'))+field('Message','<textarea name="message" rows="4" maxlength="2000"></textarea>');
    const r=await prodDialog('Update notice',body,{submit:'Post update',onSubmit:form=>prodJson(`/api/reliability/status-pages/${encodeURIComponent(pageId)}/notices/${encodeURIComponent(noticeId)}/updates`,{status:formValue(form,'status'),message:formValue(form,'message')})});
    if(r){document.querySelectorAll('dialog.prod-dialog').forEach(d=>d.close());await relAfter('Notice updated')}
  },
  async 'status-share'(id){
    const p=(rel.cache.status||[]).find(x=>x.id===id);
    if(p?.publicLink&&!confirm('Rotate the shared link? The current link stops working.'))return;
    if(!p?.publicLink&&!confirm('Create a read-only link that anyone who has it can open without signing in? It shows component names, status, uptime and notices only.'))return;
    const r=await prodJson(`/api/reliability/status-pages/${encodeURIComponent(id)}/public-link`,{});
    const url=`${String(location?.origin||'')}${r.path}`;
    await prodDialog('Shared status link',`<p class="notice success">Copy the link now. The Control Plane stores only its hash and shows it once.</p>${field('Link',`<input name="link" readonly value="${esc(url)}" spellcheck="false">`)}${field('JSON',`<input name="json" readonly value="${esc(String(location?.origin||'')+r.jsonPath)}" spellcheck="false">`)}`,{wide:true});
    await relLoad();
  },
  async 'status-unshare'(id){if(!confirm('Revoke the shared link? Anyone using it loses access.'))return;await api(`/api/reliability/status-pages/${encodeURIComponent(id)}/public-link`,{method:'DELETE'});await relAfter('Shared link revoked')},
};

document.addEventListener('click',event=>{
  const button=event.target.closest?.('[data-rel]');if(!button||button.disabled)return;
  const handler=REL_ACTIONS[button.dataset.rel];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-rel-score]')){event.preventDefault();rel.score={environment:formValue(form,'environment'),grade:formValue(form,'grade'),q:formValue(form,'q'),shown:25};relLoad()}
  else if(form?.matches?.('[data-rel-incidents]')){event.preventDefault();rel.incidentStatus=formValue(form,'status');relLoad()}
  else if(form?.matches?.('[data-rel-deps]')){event.preventDefault();rel.deps={environment:formValue(form,'environment'),sharedOnly:formChecked(form,'sharedOnly')};relLoad()}
  else if(form?.matches?.('[data-rel-impact]')){
    event.preventDefault();const kind=formValue(form,'kind');let payload;
    if(kind==='release')payload={packageId:formValue(form,'packageId'),environment:formValue(form,'environment'),action:'deploy'};
    else if(kind==='dataPlane')payload={dataPlaneId:formValue(form,'dataPlaneId'),action:'outage'};
    else payload={deploymentId:formValue(form,'deploymentId'),action:formValue(form,'action')};
    prodJson('/api/reliability/impact',payload).then(r=>{rel.impact=r;const target=q('#relImpactResult');if(target)target.innerHTML=relImpactHtml(r)}).catch(error=>toast(error.message,true));
  }
});

pageMeta.reliability=['RUN & DELIVER','Reliability','Health scorecards, change impact, on-call escalation and status pages.'];
const previousReliabilityRender=render;
render=function(){return state.view==='reliability'?renderReliability():previousReliabilityRender()};
