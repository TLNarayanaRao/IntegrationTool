// Runtime operations console: failed jobs and replay (with a dead-letter view
// for message starters), intake controls (pause intake, concurrency, rate
// limits, circuit breakers), schedule control (pause/resume/run now, blackout
// windows), operator runbooks with safe automated actions, capacity and the
// runtime command queue. Message stores and golden records (data stewardship)
// ask the running application through its agent. API: /api/runtime-ops/*.
// Every value from the API is rendered through esc(); actions use data-rops
// attributes and one delegated click handler (no inline script). Dialogs reuse
// prodDialog() from production.js (native <dialog>, scrollable body, actions
// always visible), so this file must load after production.js.
const rops={tab:'overview',serial:0,cache:{},timer:null,
  jobs:{deploymentId:'',status:'',kind:'',deadLetter:false,q:'',offset:0,limit:50},window:'1h',commandStatus:'',storeView:null};
const ROPS_TABS=[['overview','Overview'],['failed','Failed jobs'],['intake','Intake controls'],['schedules','Schedules'],
  ['stores','Message stores'],['golden','Golden records'],
  ['runbooks','Runbooks'],['capacity','Capacity'],['commands','Command queue']];
const ROPS_KINDS=[['message','Message consumers and listeners'],['http','HTTP listeners'],['timer','Timers'],['direct','Direct starters']];
const ROPS_ACTIONS=[['pause-intake','Pause intake'],['resume-intake','Resume intake'],['restart','Restart workers'],['replay-failed','Replay recent failed jobs']];
const ROPS_DAYS=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
function ropsTech(){return state.session?.teamId==='technology-team'}
function ropsCanManage(){return ropsTech()||(state.session?.roles||[]).includes('Application Manager')}
function ropsButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-rops="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function ropsTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table rops-table"><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function ropsNumber(value,digits=1){return value==null||value===''||Number.isNaN(Number(value))?'—':Number(value).toLocaleString(undefined,{maximumFractionDigits:digits})}
function ropsMs(value){if(value==null)return '—';const n=Number(value);return n>=1000?`${ropsNumber(n/1000,2)} s`:`${ropsNumber(n,1)} ms`}
function ropsName(value){return `${value.application||value.deploymentId||value.id} · ${value.environment||''}`}
function ropsReason(label='Reason (recorded in the audit trail)',value=''){return field(label,`<input name="reason" required minlength="3" maxlength="500" value="${esc(value)}">`)}
function ropsJsonPretty(value){try{return JSON.stringify(value,null,2)}catch{return String(value)}}
function ropsAgentNote(seconds){if(seconds==null)return '<em class="prod-tag danger">agent not seen</em>';return seconds>120?`<em class="prod-tag danger">agent last seen ${esc(Math.round(seconds))} s ago; commands wait in the queue</em>`:''}
async function ropsDeployments(){if(!rops.cache.deployments){const values=await api('/api/runtime-ops/intake');rops.cache.deployments=values.map(v=>({id:v.deploymentId,application:v.application,environment:v.environment,state:v.state}))}return rops.cache.deployments}
function ropsDeploymentOptions(values,blank='All deployments'){return [['',blank],...values.map(v=>[v.id,ropsName(v)])]}

// A page with thousands of deployments stays usable: a search, "needs attention" and 25 at a time.
const ROPS_PAGE=25;
rops.find={intake:{q:'',problems:false,shown:ROPS_PAGE},schedules:{q:'',problems:false,shown:ROPS_PAGE},
  machines:{q:'',problems:false,shown:ROPS_PAGE},capacity:{q:'',problems:false,shown:ROPS_PAGE}};
function ropsPick(key,values,starters,problem,noun='deployments',hint='Application, environment, Data Plane, starter'){
  const f=rops.find[key],words=f.q.toLowerCase().split(/\s+/).filter(Boolean);
  const found=values.filter(v=>{
    if(f.problems&&!problem(v))return false;
    const text=[v.application,v.environment,v.dataPlaneId,v.name,v.id,v.state,v.status,...starters(v).flatMap(s=>[s.name,s.taskId])].join(' ').toLowerCase();
    return words.every(word=>text.includes(word));
  });
  const rows=found.slice(0,f.shown),left=found.length-rows.length;
  const form=values.length>1||f.q||f.problems?`<form class="prod-filter rops-filter" data-rops-form="find" data-key="${esc(key)}" aria-label="Find ${esc(noun)}">${field('Search',input('q',f.q,'search',`maxlength="200" placeholder="${esc(hint)}"`))}${checkbox('problems','Needs attention only',f.problems)}<button type="submit">Search</button><span class="rops-found" role="status">${found.length===values.length?`${values.length} ${noun}`:`${found.length} of ${values.length} ${noun}`}</span></form>`:'';
  const more=left?`<div class="list-more"><span>Showing ${rows.length} of ${found.length}</span>${ropsButton(`Show ${Math.min(ROPS_PAGE,left)} more`,'find-more',key)}</div>`:'';
  return {rows,form,more:found.length?more:'<div class="empty">Nothing matches this search.</div>'};
}
function ropsIntakeProblem(v){return v.supported&&!v.applied||v.starters.some(s=>s.reconnecting||s.effective?.paused||String(s.status?.breaker||'').toUpperCase()==='OPEN')}
function ropsPlaneProblem(p){return String(p.status||'').toUpperCase()!=='ONLINE'||p.queue.breakersOpen.length>0}
function ropsCapacityProblem(d){return d.state==='FAILED'||Number(d.queue.openFailedJobs)>0||Number(d.jobs.errorRatePercent)>0}

// ------------------------------------------------------------------- render
function renderRuntimeOps(){
  if(!ROPS_TABS.some(([id])=>id===rops.tab))rops.tab='overview';
  setStats([]);noAction();rops.cache.deployments=null;
  q('#content').innerHTML=`<div class="prod-tabs rops-tabs" role="tablist" aria-label="Runtime operations">${ROPS_TABS.map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===rops.tab}" class="${id===rops.tab?'active':''}" data-rops="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="ropsPanel"><div class="empty">Loading…</div></div>`;
  ropsLoad();
}
async function ropsLoad(){
  const serial=++rops.serial,tab=rops.tab;
  try{let stats=null;const html=await ROPS_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===rops.serial&&state.view==='runtimeOps'&&q('#ropsPanel')){if(stats)setStats(stats);q('#ropsPanel').innerHTML=html}}
  catch(error){if(serial===rops.serial&&q('#ropsPanel'))q('#ropsPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function ropsAfter(message){toast(message);rops.cache.deployments=null;await ropsLoad()}

const ROPS_RENDER={
  async overview(){
    const o=await api('/api/runtime-ops/overview');
    (this.setStats||setStats)([metric(o.openFailedJobs,'OPEN FAILED JOBS','Waiting for replay or a decision'),metric(o.pausedStarters,'PAUSED STARTERS','Intake paused by operators, schedules or blackouts'),
      metric(o.openBreakers,'OPEN CIRCUIT BREAKERS','Starters refusing work after repeated failures'),metric(o.pendingCommands,'PENDING COMMANDS','Replays and manual runs waiting for an agent'),metric(o.reconnectingStarters??0,'STARTERS WITHOUT CONNECTION','They try to reconnect by themselves')]);
    const tiles=[['failed','Failed jobs & replay','Inspect the fault and input of failed jobs, replay one or many (optionally with an edited payload) or close them. Message starters form the dead-letter view.'],
      ['intake','Intake controls','Pause intake, cap concurrency, rate-limit and add circuit breakers per starter. Applied live, no restart or redeploy.'],
      ['schedules','Schedules','Pause, resume or run timers now, see the next run and define blackout windows. Timers can pause during maintenance windows.'],
      ['stores','Message stores','Messages waiting for delivery: browse, redeliver or drop them, pause or resume a store, and see which backup endpoints are in use.'],
      ['golden','Golden records','Data stewardship: approve, link or reject records that no match rule could decide, search golden records and merge duplicates.'],
      ['runbooks','Runbooks','Operator steps attached to alerts, with safe automated actions: pause or resume intake, restart, replay failed jobs.'],
      ['capacity','Capacity','Per machine CPU, memory, in-flight work, failed-job backlog and job latency p50/p95/p99 with trends.'],
      ['commands','Command queue','Replays and manual runs on their way to the Data Plane agents, with results.']];
    return `<p class="notice">${esc(o.deployments)} Python runtime deployment(s) visible. Runtime operations need deployments exported as Python archives; workers started before this feature pick up intake controls and failed-job capture after their next restart.</p><div class="prod-tiles">${tiles.map(([id,title,text])=>`<button type="button" class="prod-tile" data-rops="tab" data-id="${esc(id)}"><b>${esc(title)}</b><small>${esc(text)}</small></button>`).join('')}</div>`;
  },

  async failed(){
    const f=rops.jobs,deployments=await ropsDeployments();
    const result=await api('/api/runtime-ops/failed-jobs'+prodQuery({deploymentId:f.deploymentId,status:f.status,kind:f.kind,deadLetter:f.deadLetter?'true':'',q:f.q,offset:f.offset,limit:f.limit}));
    // Closing every job of the last page leaves nothing on it: go back to the page that is now the last one.
    if(!result.items.length&&result.total&&f.offset){f.offset=Math.floor((result.total-1)/f.limit)*f.limit;return ROPS_RENDER.failed()}
    rops.cache.jobs=result.items;
    const manage=ropsCanManage();
    const rows=result.items.map(j=>`<tr><td>${manage?`<input type="checkbox" data-rops-select value="${esc(j.deploymentId)}/${esc(j.id)}" aria-label="Select job">`:''}</td><td><b>${esc(j.taskName||j.taskId)}</b><small>${esc(j.application)} · ${esc(j.environment)} · ${esc(j.kind)}${j.starterType?` (${esc(j.starterType)})`:''}</small></td><td>${status(j.status)}${j.inputTruncated?' <em class="prod-tag danger">input not kept</em>':''}</td><td><b>${esc(j.fault?.faultCode||'')}</b> ${esc(j.fault?.message||'')}<small>${esc(j.fault?.activityId?`at ${j.fault.activityId}`:'')}</small></td><td>${esc(j.correlationId||'—')}</td><td>${fmt(j.failedAt||j.receivedAt)}<small>${esc((j.replays||[]).length)} replay(s)</small></td><td class="prod-row-actions">${ropsButton('Details','job-view',`${j.deploymentId}/${j.id}`)}${manage&&!j.inputTruncated&&j.status!=='REPLAY_QUEUED'?ropsButton('Replay','job-replay',`${j.deploymentId}/${j.id}`,'primary'):''}</td></tr>`);
    const statusOptions=[['','Any status'],...['NEW','REPLAY_QUEUED','REPLAYED','REPLAY_FAILED','DISCARDED','RESOLVED'].map(s=>[s,s])];
    const filter=`<form class="prod-filter rops-filter" data-rops-form="jobs">${field('Deployment',select('deploymentId',ropsDeploymentOptions(deployments),f.deploymentId))}${field('Status',select('status',statusOptions,f.status))}${field('Starter kind',select('kind',[['','Any kind'],...ROPS_KINDS],f.kind))}${field('Search',input('q',f.q,'search','maxlength="200" placeholder="Correlation id, fault, task"'))}${checkbox('deadLetter','Dead letters only (open, message starters)',f.deadLetter)}<button type="submit">Search</button></form>`;
    const counts=Object.entries(result.byStatus||{}).map(([k,v])=>`${esc(k)} ${esc(v)}`).join(' · ');
    const pager=`<div class="rops-pager"><span>${esc(result.total?`${result.offset+1}–${Math.min(result.offset+result.limit,result.total)} of ${result.total}`:'0 jobs')}</span>${ropsButton('Previous','jobs-page','prev','',result.offset<=0?'disabled':'')}${ropsButton('Next','jobs-page','next','',result.offset+result.limit>=result.total?'disabled':'')}</div>`;
    const bulk=manage?`<div class="rops-bulk">${ropsButton('Select all on page','jobs-select-all')}${ropsButton('Replay selected','jobs-replay-selected','','primary')}${ropsButton('Mark resolved','jobs-close','RESOLVED')}${ropsButton('Discard','jobs-close','DISCARDED','danger')}</div>`:'';
    return panel('Failed jobs',`Captured by the Python engine with fault and input; inputs are encrypted at rest and kept ${'for the retention period'}. ${counts}`,filter+bulk+ropsTable(['','Starter','Status','Fault','Correlation','Failed','Actions'],rows,'No failed jobs match. Failed jobs appear here when a deployed flow fails.')+pager);
  },

  async intake(){
    const values=await api('/api/runtime-ops/intake');rops.cache.intake=values;
    if(!values.length)return panel('Intake controls','Back-pressure for running flows','<div class="empty">No Python runtime deployments are visible.</div>');
    const manage=ropsCanManage(),page=ropsPick('intake',values,v=>v.starters,ropsIntakeProblem);
    return page.form+page.rows.map(v=>{
      const applied=v.applied?`<span class="prod-ok">Applied (revision ${esc(v.effectiveRevision)})</span>`:v.appliedRevision==null?'<span class="prod-bad">Not confirmed by the engine yet</span>':`<span class="prod-bad">Pending: engine at ${esc(v.appliedRevision)}, desired ${esc(v.effectiveRevision)}</span>`;
      const rows=v.starters.map(s=>{const e=s.effective||{},live=s.status||{};const limits=[e.paused?`<em class="prod-tag danger">paused${e.reason&&e.reason!=='operator'?`: ${esc(e.reason)}`:''}</em>`:'',e.maxConcurrent?`<em class="prod-tag">max ${esc(e.maxConcurrent)} concurrent</em>`:'',e.ratePerMinute?`<em class="prod-tag">${esc(e.ratePerMinute)}/min</em>`:'',e.breaker?`<em class="prod-tag">breaker ${esc(e.breaker.failureThreshold)} failures / ${esc(e.breaker.cooldownSeconds)} s</em>`:''].join(' ')||'<small>No limits</small>';
        return `<tr><td><b>${esc(s.name||s.taskId)}</b><small>${esc(s.kind)}${s.eventType?` · ${esc(s.eventType)}`:''}${s.state==='STOPPED'?' · stopped':''}</small></td><td>${limits}</td><td>${live.breaker?status(live.breaker):'—'}${s.reconnecting?`<small class="prod-bad">no connection for ${s.reconnecting.atLeast?'at least ':''}${esc(deskDuration(s.reconnecting.seconds))}</small>`:live.waitingFor?`<small>waiting: ${esc(live.waitingFor)}</small>`:''}</td><td>${esc(ropsNumber(live.inFlight,0))} in flight<small>${esc(ropsNumber(live.admitted,0))} admitted · ${esc(ropsNumber(live.rejected,0))} refused · ${esc(ropsNumber(live.failed,0))} failed</small></td><td class="prod-row-actions">${manage?ropsButton('Edit','intake-edit',`${v.deploymentId}/${s.taskId}`):''}</td></tr>`});
      const actions=manage?ropsButton('Pause all intake','intake-pause-all',v.deploymentId,'danger')+ropsButton('Resume all','intake-resume-all',v.deploymentId)+ropsButton('History','intake-history',v.deploymentId):ropsButton('History','intake-history',v.deploymentId);
      return panel(ropsName(v),`${v.dataPlaneId} · revision ${v.revision}${v.updatedBy?` by ${v.updatedBy}`:''}`,`<p class="rops-applied">${applied} ${ropsAgentNote(v.agentLastSeenSeconds)}${v.supported?'':' <em class="prod-tag danger">not supported here (Kubernetes, an older Linux agent or a non-Python package)</em>'}</p>`+ropsTable(['Starter','Controls','Breaker','Live','Actions'],rows,'This deployment has no Starter Tasks.'),actions);
    }).join('')+page.more;
  },

  async schedules(){
    const values=await api('/api/runtime-ops/schedules');rops.cache.schedules=values;
    if(!values.length)return panel('Schedules','Timer starters','<div class="empty">No visible deployment has timer starters.</div>');
    const manage=ropsCanManage(),page=ropsPick('schedules',values,v=>v.timers,v=>v.timers.some(t=>t.effectivePaused||t.starterStopped));
    return page.form+page.rows.map(v=>{
      const rows=v.timers.map(t=>`<tr><td><b>${esc(t.name||t.taskId)}</b><small>${esc(t.kind)}${t.starterStopped?' · starter stopped':''}</small></td><td>${t.effectivePaused?`${status('PAUSED')}<small>${esc(t.pausedBecause||'')}</small>`:status('ACTIVE')}${t.paused&&t.pauseReason?`<small>${esc(t.pausedBy||'')}: ${esc(t.pauseReason)}</small>`:''}</td><td>${fmt(t.nextRunAt)}<small>last job ${fmt(t.lastJobAt)}</small></td><td>${t.nextBlackout?`${esc(t.nextBlackout.name)}${t.nextBlackout.active?' <em class="prod-tag danger">active</em>':''}<small>${fmt(t.nextBlackout.startsAt)} – ${fmt(t.nextBlackout.endsAt)}</small>`:'—'}</td><td class="prod-row-actions">${manage?(t.paused?ropsButton('Resume','schedule-resume',`${v.deploymentId}/${t.taskId}`):ropsButton('Pause','schedule-pause',`${v.deploymentId}/${t.taskId}`))+ropsButton('Run now','schedule-run',`${v.deploymentId}/${t.taskId}`,'primary'):''}</td></tr>`);
      const blackouts=v.blackouts.map(b=>`<tr><td><b>${esc(b.name)}</b><small>${esc(b.reason||'')}</small></td><td>${b.type==='daily'?`${esc(b.dailyStart)}–${esc(b.dailyEnd)} UTC<small>${esc((b.days||[]).map(d=>ROPS_DAYS[d]).join(', '))}</small>`:`${fmt(b.startsAt)}<small>until ${fmt(b.endsAt)}</small>`}</td><td>${esc((b.starterIds||[]).join(', ')||'All timers')}</td><td class="prod-row-actions">${manage?ropsButton('Delete','blackout-delete',`${v.deploymentId}/${b.id}`,'danger'):''}</td></tr>`);
      const actions=manage?ropsButton('New blackout window','blackout-new',v.deploymentId,'primary')+ropsButton(v.pauseDuringMaintenance?'Keep running in maintenance':'Pause during maintenance','schedule-maintenance',v.deploymentId):'';
      return panel(ropsName(v),`${v.pauseDuringMaintenance?'Timers pause during maintenance windows':'Timers keep running during maintenance windows'}${v.maintenanceActive?' · a maintenance window is active now':''}`,`${v.supported?'':'<p class="notice failure">Pause and blackouts need a Python runtime on a host or agent Data Plane.</p>'}`+ropsTable(['Timer','State','Next run','Next blackout','Actions'],rows,'No timers.')+`<h3 class="rops-subtitle">Blackout windows</h3>`+ropsTable(['Window','When','Timers','Actions'],blackouts,'No blackout windows.'),actions);
    }).join('')+page.more;
  },

  async stores(){
    const values=(await api('/api/runtime-ops/stores')).filter(v=>v.stores.length||v.endpoints.length);
    const manage=ropsCanManage(),empty='Stores appear here when a running application uses the Store Message activity.';
    if(!values.length)return panel('Message stores','Store and forward for running flows',`<div class="empty">${esc(empty)}</div>`);
    const after=s=>s.failAction==='move'?`then move to ${s.failStore}`:s.failAction==='drop'?'then drop':'then pause the store';
    return values.map(v=>{
      const rows=v.stores.map(s=>`<tr><td><b>${esc(s.name)}</b><small>${esc(s.maxAttempts)} attempt(s), ${esc(after(s))}</small></td><td>${status(s.active?'ACTIVE':'PAUSED')}${s.reason?`<small>${esc(s.reason)}</small>`:''}</td><td>${esc(ropsNumber(s.waiting,0))}<small>${esc(ropsNumber(s.inDelivery,0))} in delivery</small></td><td>${esc(ropsNumber(s.failed,0))}</td><td>${s.oldestAt?fmt(s.oldestAt):'—'}</td><td class="prod-row-actions">${manage?ropsButton('Browse','store-open',`${v.deploymentId}/${s.name}`)+(s.active?ropsButton('Pause','store-pause',`${v.deploymentId}/${s.name}`):ropsButton('Resume','store-resume',`${v.deploymentId}/${s.name}`,'primary')):''}</td></tr>`);
      const ends=v.endpoints.map(e=>`<tr><td><b>${esc(e.endpoint)}</b><small>${esc(e.instanceId||'')}</small></td><td>${esc(e.error||'')}</td><td>${esc(ropsNumber(e.failures,0))}</td><td>${Number(e.retryInSeconds)>0?`in ${esc(ropsNumber(e.retryInSeconds,0))} s`:'with the next request'}</td></tr>`);
      return panel(ropsName(v),`${v.dataPlaneId}${v.statusAgeSeconds==null?'':` · reported ${Math.round(v.statusAgeSeconds)} s ago`}`,(v.agentLastSeenSeconds==null||v.agentLastSeenSeconds>120?`<p class="rops-applied">${ropsAgentNote(v.agentLastSeenSeconds)}</p>`:'')
        +ropsTable(['Store','State','Waiting','Failed at least once','Oldest message','Actions'],rows,empty)
        +(ends.length?`<h3 class="rops-subtitle">Endpoints out of use (backup in use)</h3>`+ropsTable(['Endpoint','Last problem','Failures','Tried again'],ends,''):'')+ropsStoreDetail(v.deploymentId,'stores'));
    }).join('');
  },

  async golden(){
    const values=(await api('/api/runtime-ops/stores')).filter(v=>v.golden.length);const manage=ropsCanManage();
    if(!values.length)return panel('Golden records','Data stewardship','<div class="empty">Record types appear here when a running application uses the Match Golden Record activity.</div>');
    return values.map(v=>{
      const rows=v.golden.map(g=>`<tr><td><b>${esc(g.domain)}</b></td><td>${esc(ropsNumber(g.records,0))}</td><td>${g.quarantined?`<em class="prod-tag danger">${esc(ropsNumber(g.quarantined,0))} to decide</em>`:'0'}</td><td class="prod-row-actions">${manage?ropsButton('Search records','golden-open',`${v.deploymentId}/${g.domain}`)+ropsButton('Review quarantine','quarantine-open',`${v.deploymentId}/${g.domain}`,g.quarantined?'primary':''):''}</td></tr>`);
      return panel(ropsName(v),v.dataPlaneId,(v.agentLastSeenSeconds==null||v.agentLastSeenSeconds>120?`<p class="rops-applied">${ropsAgentNote(v.agentLastSeenSeconds)}</p>`:'')
        +ropsTable(['Record type','Golden records','Quarantine','Actions'],rows,'')+ropsStoreDetail(v.deploymentId,'golden'));
    }).join('');
  },

  async runbooks(){
    const [values,runs]=await Promise.all([api('/api/runtime-ops/runbooks'),api('/api/runtime-ops/runbook-runs?limit=50'),ropsDeployments().catch(()=>[])]);rops.cache.runbooks=values;
    const manage=ropsCanManage();
    const rows=values.map(r=>`<tr><td><b>${esc(r.name)}</b><small>${esc((r.steps||[]).length)} step(s)${r.description?` · ${esc(r.description.slice(0,120))}`:''}</small></td><td>${esc(r.deploymentId?ropsName((rops.cache.deployments||[]).find(d=>d.id===r.deploymentId)||{id:r.deploymentId}):'Alert target or chosen deployment')}</td><td>${esc((r.actions||[]).map(a=>a.type).join(', ')||'Steps only')}</td><td>${r.automatic?'<em class="prod-tag danger">automatic</em>':''}${(r.ruleIds||[]).length?`<small>${esc(r.ruleIds.length)} alert rule(s)</small>`:''}${r.enabled?'':' <em class="prod-tag">disabled</em>'}</td><td class="prod-row-actions">${ropsButton('Open','runbook-view',r.id)}${manage?ropsButton('Run','runbook-run',r.id,'primary')+ropsButton('Edit','runbook-edit',r.id)+ropsButton('Delete','runbook-delete',r.id,'danger'):''}</td></tr>`);
    const runRows=runs.map(r=>`<tr><td><b>${esc(r.runbookName)}</b><small>${esc(r.trigger)}${r.dryRun?' · dry run':''}</small></td><td>${status(r.status)}</td><td>${esc((r.actions||[]).map(a=>`${a.type}: ${a.status}`).join(', '))}</td><td>${esc(r.by)}<small>${esc(r.reason||'')}</small></td><td>${fmt(r.startedAt)}</td></tr>`);
    return panel('Runbooks','Steps for operators plus safe automated actions. Automatic runbooks run once per firing incident, with cooldown and hourly limits.',ropsTable(['Runbook','Target','Actions','Trigger','Actions'],rows,'No runbooks yet.'),manage?ropsButton('New runbook','runbook-new','','primary'):'')
      +panel('Recent runs','Every run is in the audit trail',ropsTable(['Runbook','Status','Actions','By','Started'],runRows,'No runs yet.'));
  },

  async capacity(){
    const r=await api('/api/runtime-ops/capacity'+prodQuery({window:rops.window}));
    const windowForm=`<form class="prod-filter rops-filter" data-rops-form="capacity">${field('Window',select('window',[['15m','15 minutes'],['1h','1 hour'],['6h','6 hours'],['24h','24 hours'],['7d','7 days']],rops.window))}<button type="submit">Show</button></form>`;
    const machines=ropsPick('machines',r.planes,()=>[],ropsPlaneProblem,'machines','Machine name, ID or status'),page=ropsPick('capacity',r.deployments,()=>[],ropsCapacityProblem,'deployments','Application, environment, Data Plane, state');
    const cards=machines.rows.map(p=>{const j=p.jobs,qp=p.queue,h=p.host;
      const count=value=>Math.max(0,Number(value)||0);const peak=Math.max(1,...p.trend.map(t=>count(t.jobs)));
      const bars=p.trend.map(t=>`<span class="rops-bar${count(t.failed)?' failed':''}" style="--h:${Math.round(count(t.jobs)*100/peak)}%" title="${esc(fmt(t.start))}: ${esc(count(t.jobs))} jobs, ${esc(count(t.failed))} failed, p95 ${esc(ropsMs(t.p95Ms))}"></span>`).join('');
      const hostRows=h?prodDetail([['CPU',esc(`${ropsNumber(h.cpuPercent)} %`)],['Memory',esc(`${ropsNumber(h.memoryPercent)} %`)],['Disk',esc(`${ropsNumber(h.diskPercent)} %`)],['Processes',esc(ropsNumber(h.processCount,0))],['Free slots',esc(ropsNumber(p.freeSlots,0))]]):'';
      return `<section class="panel rops-card"><div class="panel-title"><div><h2>${esc(p.name)}</h2><small>${esc(p.deployments)} deployment(s), ${esc(p.running)} running · agent ${esc(p.agentMode||'—')}</small></div>${status(p.status||'UNKNOWN')}</div>
        <div class="rops-kpis">${metric(ropsNumber(j.jobs,0),'JOBS',`${ropsNumber(j.errorRatePercent,2)} % failed`)}${metric(ropsMs(j.p50Ms),'P50')}${metric(ropsMs(j.p95Ms),'P95')}${metric(ropsMs(j.p99Ms),'P99')}${metric(ropsNumber(qp.inFlight,0),'IN FLIGHT',`${qp.startersWaiting} starter(s) holding back`)}${metric(ropsNumber(qp.openFailedJobs,0),'OPEN FAILED JOBS',`${qp.pendingCommands} pending command(s)`)}</div>
        <div class="rops-trend" role="img" aria-label="Jobs over the window">${bars}</div>${qp.breakersOpen.length?`<p class="notice failure">Open breakers: ${esc(qp.breakersOpen.join(', '))}</p>`:''}${hostRows}</section>`}).join('');
    const rows=page.rows.map(d=>`<tr><td><b>${esc(d.application)}</b><small>${esc(d.environment)} · ${esc(d.dataPlaneId)}</small></td><td>${status(d.state)}</td><td>${esc(ropsNumber(d.jobs.jobs,0))}<small>${esc(ropsNumber(d.jobs.errorRatePercent,2))} % failed</small></td><td>${esc(ropsMs(d.jobs.p50Ms))} / ${esc(ropsMs(d.jobs.p95Ms))} / ${esc(ropsMs(d.jobs.p99Ms))}</td><td>${esc(ropsNumber(d.queue.inFlight,0))} in flight<small>${esc(d.queue.openFailedJobs)} failed jobs open</small></td><td>${d.metricsEnabled?'':'<small>Activity timing is off</small>'}</td></tr>`);
    return windowForm+(r.hostMetrics?'':'<p class="notice">Host CPU, memory and disk are visible to the Technology Team only.</p>')+(r.trendTruncated?'<p class="notice">This window holds more jobs than one chart can load: the numbers are exact, the bars show part of the jobs. Choose a shorter window for a full chart.</p>':'')+(r.planes.length?`${machines.form}<div class="rops-cards">${cards}</div>${machines.more}`:'<div class="empty">No machines.</div>')
      +panel('Deployments','Job latency is measured per job (correlation) from activity timing; switch timing on per deployment to collect it',r.deployments.length?page.form+(rows.length?ropsTable(['Deployment','State','Jobs','p50 / p95 / p99','Queue',''],rows,''):'')+page.more:'<div class="empty">No deployments.</div>');
  },

  async commands(){
    const values=await api('/api/runtime-ops/commands'+prodQuery({status:rops.commandStatus,limit:200}));
    const rows=values.map(c=>`<tr><td><b>${esc(c.spec?.taskId||c.origin?.label||'')}</b><small>${esc(c.application)} · ${esc(c.origin?.kind||'')}</small></td><td>${status(c.status)}${c.attempts>1?`<small>${esc(c.attempts)} deliveries</small>`:''}</td><td>${esc(c.dataPlaneId)}</td><td>${esc(c.createdBy?.name||'')}<small>${esc(c.reason||'')}</small></td><td>${fmt(c.createdAt)}<small>${c.completedAt?`finished ${fmt(c.completedAt)}`:`expires ${fmt(c.expiresAt)}`}</small></td><td>${esc(c.result?.fault?.message||c.result?.message||c.result?.status||'')}</td><td class="prod-row-actions">${c.status==='QUEUED'&&ropsCanManage()?ropsButton('Cancel','command-cancel',c.id,'danger'):''}</td></tr>`);
    const form=`<form class="prod-filter rops-filter" data-rops-form="commands">${field('Status',select('status',[['','Any status'],...['QUEUED','DELIVERED','SUCCEEDED','FAILED','EXPIRED','CANCELLED','UNKNOWN'].map(s=>[s,s])],rops.commandStatus))}<button type="submit">Filter</button></form>`;
    return panel('Command queue','Commands are delivered on the agent\'s next poll and run at most once. Undelivered commands expire; a lost run is reported UNKNOWN, never repeated.',form+ropsTable(['Task','Status','Machine','Requested by','When','Result','Actions'],rows,'No commands.'),ropsButton('Refresh','refresh'));
  },
};

// ------------------------------------ message stores and golden records
const ROPS_REASONS={AMBIGUOUS:'More than one golden record matches',NEEDS_APPROVAL:'No golden record matches; a new one needs approval',POTENTIAL_DUPLICATE:'This source already has another record for the matching golden record'};
function ropsStoreDetail(deploymentId,tab){
  const v=rops.storeView;if(!v||v.deploymentId!==deploymentId||v.tab!==tab)return '';
  const title={browse:'Messages in',golden:'Golden records of type',quarantine:'Quarantine of'}[v.action];
  const head=`<h3 class="rops-subtitle">${esc(title)} ${esc(v.name)}</h3>`,close=ropsButton('Close','store-close');
  if(v.error)return head+`<p class="notice failure">${esc(v.error)}</p><div class="rops-bulk">${ropsButton('Try again','store-reload')}${close}</div>`;
  if(!v.result)return head+`<p class="notice" role="status">Asking the application on its Data Plane…</p><div class="rops-bulk">${close}</div>`;
  const items=Array.isArray(v.result.items)?v.result.items:[],total=Number(v.result.total)||0,row=id=>`${deploymentId}/${id}`;
  const pager=`<div class="rops-pager"><span>${esc(total?`${v.offset+1}–${v.offset+items.length} of ${total}`:'0')}</span>${ropsButton('Previous','store-page','prev','',v.offset<=0?'disabled':'')}${ropsButton('Next','store-page','next','',v.offset+v.limit>=total?'disabled':'')}</div>`;
  if(v.action==='browse')return head+`<div class="rops-bulk">${ropsButton('Select all on page','jobs-select-all')}${ropsButton('Redeliver selected','store-redeliver','','primary')}${ropsButton('Drop selected','store-drop','','danger')}${ropsButton('Refresh','store-reload')}${close}</div>`
    +ropsTable(['','Message','State','Attempts','Last error','Content'],items.map(m=>`<tr><td><input type="checkbox" data-rops-select value="${esc(row(m.id))}" aria-label="Select message ${esc(m.messageKey||m.id)}"></td><td><b>${esc(m.messageKey||m.id)}</b><small>stored ${fmt(m.storedAt)}${m.origin?` · from ${esc(m.origin)}`:''}</small></td><td>${esc(m.state)}${m.nextAttemptAt?`<small>${fmt(m.nextAttemptAt)}</small>`:''}</td><td>${esc(m.attempts)}</td><td>${esc(m.error||'—')}</td><td><pre class="rops-pre rops-preview">${esc(m.preview)}</pre></td></tr>`),'The store is empty.')+pager;
  if(v.action==='quarantine')return head+`<div class="rops-bulk">${ropsButton('Refresh','store-reload')}${close}</div>`
    +ropsTable(['Source record','Why it waits','Content','Matching golden records','Actions'],items.map(m=>`<tr><td><b>${esc(m.source)}</b><small>${esc(m.sourceId)} · ${fmt(m.createdAt)}</small></td><td>${esc(ROPS_REASONS[m.reason]||m.reason)}</td><td><pre class="rops-pre rops-preview">${esc(m.preview)}</pre></td><td>${(m.candidates||[]).map(c=>`<small>${esc(c.goldenId)}</small><pre class="rops-pre rops-preview">${esc(c.preview)}</pre>${ropsButton('Link to this record','steward-link',`${m.id}/${c.goldenId}`)}`).join('')||'—'}</td><td class="prod-row-actions">${ropsButton('Approve as new','steward-approve',m.id,'primary')}${ropsButton('Link to another','steward-link',`${m.id}/`)}${ropsButton('Reject','steward-reject',m.id,'danger')}</td></tr>`),'Nothing waits for a decision.')+pager;
  return head+`<form class="prod-filter rops-filter" data-rops-form="golden">${field('Search',input('q',v.q,'search','maxlength="200" placeholder="Golden ID, source record ID or text"'))}<button type="submit">Search</button>${close}</form>`
    +ropsTable(['Golden record','Content','Source records','Actions'],items.map(m=>`<tr><td><b>${esc(m.goldenId)}</b><small>version ${esc(m.version)} · ${fmt(m.updatedAt)}</small></td><td><pre class="rops-pre rops-preview">${esc(m.preview)}</pre></td><td>${esc((m.sources||[]).map(s=>`${s.source}: ${s.sourceId}`).join(', ')||'—')}</td><td class="prod-row-actions">${ropsButton('Merge a duplicate','golden-merge',m.goldenId)}</td></tr>`),'No golden record matches.')+pager;
}
async function ropsStoreCall(deploymentId,payload,current=()=>true){
  const queued=await prodJson(`/api/runtime-ops/stores/${encodeURIComponent(deploymentId)}/actions`,payload);
  for(let attempt=0;attempt<180&&current();attempt++){
    const r=await api(`/api/runtime-ops/stores/results/${encodeURIComponent(queued.commandId)}`);
    if(r.finished){if(r.status!=='SUCCEEDED')throw Error(r.message||`The request ended as ${r.status}`);if(!r.output)throw Error('The answer is no longer available; try again');return r.output}
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  if(!current())return null;
  throw Error('The application did not answer in time. The request stays in the command queue until it expires.');
}
async function ropsStoreOpen(deploymentId,name,action,offset=0,q=''){
  const v=rops.storeView={deploymentId,name,action,tab:action==='browse'?'stores':'golden',offset,limit:25,q,result:null,error:''};
  const current=()=>rops.storeView===v;
  await ropsLoad();
  try{v.result=await ropsStoreCall(deploymentId,{action,limit:v.limit,offset,...(action==='browse'?{storeName:name}:{goldenDomain:name}),...(q?{q}:{})},current)}
  catch(error){v.error=error.message}
  // The last message of the last page was handled: show the page that is now the last one.
  const total=Number(v.result?.total)||0;
  if(current()&&offset&&total&&!v.result.items?.length)return ropsStoreOpen(deploymentId,name,action,Math.floor((total-1)/v.limit)*v.limit,q);
  if(current()&&rops.tab===v.tab)await ropsLoad();
}
async function ropsStoreReload(){const v=rops.storeView;if(v)await ropsStoreOpen(v.deploymentId,v.name,v.action,v.offset,v.q)}
async function ropsStoreChange(deploymentId,title,text,submit,payload,done,fields=''){
  const result=await prodDialog(title,`<p>${esc(text)}</p>${fields}${ropsReason()}`,{submit,onSubmit:form=>ropsStoreCall(deploymentId,{...(typeof payload==='function'?payload(form):payload),reason:formValue(form,'reason')},()=>form.isConnected)});
  if(!result)return;toast(done(result));
  if(rops.storeView?.deploymentId===deploymentId)await ropsStoreReload();else await ropsLoad();
}

// ------------------------------------------------------------------ actions
function ropsSplit(id){const index=String(id).indexOf('/');return [id.slice(0,index),id.slice(index+1)]}
function ropsSelected(){return [...document.querySelectorAll('#ropsPanel input[data-rops-select]:checked')].map(x=>ropsSplit(x.value))}
function ropsGroup(pairs){const groups={};for(const [d,j] of pairs)(groups[d]||=[]).push(j);return groups}
function ropsParseInput(text){if(!text.trim())throw Error('Enter the payload as JSON');try{return JSON.parse(text)}catch(error){throw Error(`The payload is not valid JSON: ${error.message}`)}}

const ROPS_ACTIONS_HANDLERS={
  async tab(id){rops.tab=id;rops.storeView=null;renderRuntimeOps()},
  async refresh(){await ropsLoad()},
  async 'find-more'(key){rops.find[key].shown+=ROPS_PAGE;await ropsLoad()},
  async 'jobs-page'(direction){const f=rops.jobs;f.offset=Math.max(0,f.offset+(direction==='next'?f.limit:-f.limit));await ropsLoad()},
  async 'jobs-select-all'(){document.querySelectorAll('#ropsPanel input[data-rops-select]').forEach(x=>{x.checked=true})},
  async 'job-view'(id){
    const [deploymentId,jobId]=ropsSplit(id);const j=await api(`/api/runtime-ops/failed-jobs/${encodeURIComponent(deploymentId)}/${encodeURIComponent(jobId)}`);
    const replays=(j.replays||[]).map(r=>`<tr><td>${status(r.status)}</td><td>${esc(r.requestedBy||r.by||'')}<small>${esc(r.reason||'')}</small></td><td>${r.editedInput?'<em class="prod-tag">edited payload</em>':''}</td><td>${fmt(r.requestedAt||r.at)}</td><td>${esc(r.result?.fault?.message||r.result?.message||'')}</td></tr>`);
    const body=prodDetail([['Starter',esc(`${j.taskName||j.taskId} (${j.kind}${j.starterType?`, ${j.starterType}`:''})`)],['Deployment',esc(`${j.application} · ${j.environment} · ${j.dataPlaneId}`)],['Status',status(j.status)],
      ['Fault',`<b>${esc(j.fault?.faultCode||'')}</b> <span class="rops-fault">${esc(j.fault?.message||'')}</span>${j.fault?.activityId?`<small>at activity ${esc(j.fault.activityId)}</small>`:''}`],['Correlation id',esc(j.correlationId||'—')],['Run id',esc(j.runId||'—')],['Failed',fmt(j.failedAt)],['Replay entry',esc(`${j.mode}${j.entryActivityId?` at ${j.entryActivityId}`:''}`)]])
      +(j.knownError?`<h3 class="rops-subtitle">Known error</h3>${opkKnown(j.knownError)}`:'')
      +(j.inputTruncated?'<p class="notice failure">The input was too large or not serialisable, so it was not kept. This job cannot be replayed from here.</p>':`<h3 class="rops-subtitle">Input${j.inputEncoding==='base64'?' (base64)':''}</h3><pre class="rops-pre">${esc(ropsJsonPretty(j.input))}</pre>${(j.inputLossy||[]).length?`<p class="notice">Some values were converted to text when captured: ${esc(j.inputLossy.join(', '))}</p>`:''}`)
      +`<h3 class="rops-subtitle">Replays</h3>`+ropsTable(['Status','By','Payload','When','Result'],replays,'Not replayed yet.');
    await prodDialog('Failed job',body,{wide:true});
  },
  async 'job-replay'(id){
    const [deploymentId,jobId]=ropsSplit(id);const j=await api(`/api/runtime-ops/failed-jobs/${encodeURIComponent(deploymentId)}/${encodeURIComponent(jobId)}`);
    const editable=j.inputEncoding==='json';
    const body=`<p>Replays <b>${esc(j.taskName||j.taskId)}</b> on ${esc(j.dataPlaneId)} as a new job. The original failed job stays for reference.</p>`+ropsReason()
      +(editable?checkbox('useEditedInput','Replay with an edited payload',false)+field('Payload (JSON)',`<textarea name="input" rows="10" spellcheck="false">${esc(ropsJsonPretty(j.input))}</textarea>`,'Used only when "Replay with an edited payload" is ticked.'):'');
    const result=await prodDialog('Replay failed job',body,{submit:'Queue replay',wide:true,onSubmit:form=>{const edited=editable&&formChecked(form,'useEditedInput');
      return prodJson('/api/runtime-ops/failed-jobs/replay',{deploymentId,jobIds:[jobId],reason:formValue(form,'reason'),useEditedInput:edited,...(edited?{input:ropsParseInput(form.elements.input.value)}:{})})}});
    if(result)await ropsAfter(result.queued.length?'Replay queued for the Data Plane agent':`Not queued: ${result.skipped.map(s=>s.reason).join('; ')}`);
  },
  async 'jobs-replay-selected'(){
    const groups=ropsGroup(ropsSelected());const total=Object.values(groups).reduce((n,v)=>n+v.length,0);
    if(!total){toast('Select failed jobs first',true);return}
    const result=await prodDialog('Replay selected jobs',`<p>Replays ${esc(total)} job(s) with their original input, at most 100 per deployment. Jobs whose replay is pending or whose input was not kept are skipped.</p>`+ropsReason(),
      {submit:'Queue replays',onSubmit:async form=>{const outcome={queued:0,skipped:0};for(const [deploymentId,jobIds] of Object.entries(groups)){const r=await prodJson('/api/runtime-ops/failed-jobs/replay',{deploymentId,jobIds:jobIds.slice(0,100),reason:formValue(form,'reason')});outcome.queued+=r.queued.length;outcome.skipped+=r.skipped.length}return outcome}});
    if(result)await ropsAfter(`${result.queued} replay(s) queued, ${result.skipped} skipped`);
  },
  async 'jobs-close'(outcome){
    const groups=ropsGroup(ropsSelected());const total=Object.values(groups).reduce((n,v)=>n+v.length,0);
    if(!total){toast('Select failed jobs first',true);return}
    const label=outcome==='DISCARDED'?'Discard':'Mark resolved';
    const result=await prodDialog(`${label}: ${total} job(s)`,`<p>${outcome==='DISCARDED'?'Discarded jobs are closed without replay and their stored input is deleted.':'Resolved jobs were handled outside MINA. Their stored input is kept until the retention period ends; use Discard to delete it now.'}</p>`+ropsReason(),
      {submit:label,onSubmit:async form=>{let updated=0;for(const [deploymentId,jobIds] of Object.entries(groups))updated+=(await prodJson('/api/runtime-ops/failed-jobs/close',{deploymentId,jobIds,outcome,reason:formValue(form,'reason')})).updated.length;return {updated}}});
    if(result)await ropsAfter(`${result.updated} job(s) closed`);
  },

  async 'intake-edit'(id){
    const [deploymentId,taskId]=ropsSplit(id);const view=(rops.cache.intake||[]).find(v=>v.deploymentId===deploymentId);const starter=view?.starters.find(s=>s.taskId===taskId);
    if(!view||!starter)throw Error('Reload the page and try again');const s=starter.settings||{};
    const body=`<p><b>${esc(starter.taskName||starter.taskId)}</b> (${esc(starter.kind)}) on ${esc(ropsName(view))}. Changes apply to running workers within seconds; nothing restarts.</p>`
      +checkbox('paused','Pause intake (no new jobs start; running jobs finish)',Boolean(s.paused))
      +field('Maximum concurrent jobs',input('maxConcurrent',s.maxConcurrent??'','number','min="1" max="10000"'),'Per worker instance. Empty means no limit.')
      +field('Rate limit (jobs per minute)',input('ratePerMinute',s.ratePerMinute??'','number','min="1" max="600000"'),'Per worker instance. HTTP callers get 429 with Retry-After; consumers wait.')
      +field('Circuit breaker: consecutive failures',input('failureThreshold',s.breaker?.failureThreshold??'','number','min="1" max="10000"'),'Empty disables the breaker. When open, intake stops for the cool-down, then one trial job runs.')
      +field('Circuit breaker: cool-down seconds',input('cooldownSeconds',s.breaker?.cooldownSeconds??60,'number','min="1" max="86400"'))+ropsReason();
    const result=await prodDialog('Intake controls',body,{submit:'Apply',onSubmit:form=>{const threshold=formNumber(form,'failureThreshold');
      return prodJson(`/api/runtime-ops/intake/${encodeURIComponent(deploymentId)}/${encodeURIComponent(taskId)}`,{paused:formChecked(form,'paused'),maxConcurrent:formNumber(form,'maxConcurrent'),ratePerMinute:formNumber(form,'ratePerMinute'),
        breaker:threshold?{failureThreshold:threshold,cooldownSeconds:formNumber(form,'cooldownSeconds')||60}:null,reason:formValue(form,'reason'),expectedRevision:view.revision},'PUT')}});
    if(result)await ropsAfter(`Intake controls saved (revision ${result.revision})`);
  },
  async 'intake-pause-all'(deploymentId){await ropsBulkIntake(deploymentId,'pause-all','Pause all intake','Stops new work from message consumers, listeners and HTTP endpoints. Timers are controlled on the Schedules tab.')},
  async 'intake-resume-all'(deploymentId){await ropsBulkIntake(deploymentId,'resume-all','Resume all intake','Clears operator pauses for the chosen starter kinds. Concurrency and rate limits stay.')},
  async 'intake-history'(deploymentId){
    const view=(rops.cache.intake||[]).find(v=>v.deploymentId===deploymentId);if(!view)throw Error('Reload the page and try again');
    const rows=view.history.map(h=>`<tr><td>${esc(h.revision)}</td><td>${esc(h.by||'')}<small>${esc(h.reason||'')}</small></td><td>${fmt(h.at)}</td><td><small>${esc(Object.entries(h.starters||{}).map(([k,v])=>`${k}: ${Object.keys(v).join(', ')||'none'}`).join('; ')||'No controls')}</small></td><td class="prod-row-actions">${ropsCanManage()&&h.revision!==view.revision?ropsButton('Roll back to this','intake-rollback',`${deploymentId}/${h.revision}`):''}</td></tr>`);
    await prodDialog(`Intake history · ${ropsName(view)}`,ropsTable(['Revision','By','When','Controls','Actions'],rows,'No changes yet.')+(ropsCanManage()?`<p><small>Roll back to revision 0 to clear every control.</small></p>${ropsButton('Roll back to revision 0 (no controls)','intake-rollback',`${deploymentId}/0`)}`:''),{wide:true});
  },
  async 'intake-rollback'(id){
    const [deploymentId,revision]=ropsSplit(id);document.querySelector('dialog.prod-dialog[open]')?.close();
    const result=await prodDialog(`Roll back intake controls to revision ${revision}`,'<p>Restores the controls of that revision as a new revision.</p>'+ropsReason(),{submit:'Roll back',onSubmit:form=>prodJson(`/api/runtime-ops/intake/${encodeURIComponent(deploymentId)}/rollback`,{revision:Number(revision),reason:formValue(form,'reason')})});
    if(result)await ropsAfter(`Rolled back (new revision ${result.revision})`);
  },

  async 'store-open'(id){const [d,name]=ropsSplit(id);await ropsStoreOpen(d,name,'browse')},
  async 'golden-open'(id){const [d,name]=ropsSplit(id);await ropsStoreOpen(d,name,'golden')},
  async 'quarantine-open'(id){const [d,name]=ropsSplit(id);await ropsStoreOpen(d,name,'quarantine')},
  async 'store-close'(){rops.storeView=null;await ropsLoad()},
  async 'store-reload'(){await ropsStoreReload()},
  async 'store-page'(direction){const v=rops.storeView;if(v)await ropsStoreOpen(v.deploymentId,v.name,v.action,Math.max(0,v.offset+(direction==='next'?v.limit:-v.limit)),v.q)},
  async 'store-pause'(id){const [d,name]=ropsSplit(id);await ropsStoreChange(d,`Pause ${name}`,'Take Message finds nothing until the store is resumed. New messages are still stored, and a delivery in progress can finish.','Pause',{action:'deactivate',storeName:name},()=>`${name} is paused; the table follows within seconds`)},
  async 'store-resume'(id){const [d,name]=ropsSplit(id);await ropsStoreChange(d,`Resume ${name}`,'Deliveries start again. Waiting messages get a new set of attempts.','Resume',{action:'activate',storeName:name},()=>`${name} is active; the table follows within seconds`)},
  async 'store-redeliver'(){await ropsStoreMessages('redeliver','Redeliver','The messages get a new set of attempts and are delivered as soon as possible. A message in a fail store returns to the store it came from. Messages being delivered right now are skipped.')},
  async 'store-drop'(){await ropsStoreMessages('drop','Drop','The messages are deleted from the store. This cannot be undone. Messages being delivered right now are skipped.')},
  async 'steward-approve'(id){const v=rops.storeView;await ropsStoreChange(v.deploymentId,'Approve as a new golden record','The record becomes a new golden record, linked to its source record.','Approve',{action:'approve',goldenDomain:v.name,quarantineId:id},()=>'Golden record created')},
  async 'steward-reject'(id){const v=rops.storeView;await ropsStoreChange(v.deploymentId,'Reject record','The record leaves the quarantine without a golden record. It comes back when the source sends it again.','Reject',{action:'reject',goldenDomain:v.name,quarantineId:id},()=>'Record rejected')},
  async 'steward-link'(id){const v=rops.storeView,[quarantineId,goldenId]=ropsSplit(id);await ropsStoreChange(v.deploymentId,'Link to a golden record','The source record is linked and updates the golden record.','Link',form=>({action:'link',goldenDomain:v.name,quarantineId,goldenId:formValue(form,'goldenId')}),()=>'Record linked',field('Golden ID',input('goldenId',goldenId,'text','required maxlength="200"')))},
  async 'golden-merge'(id){const v=rops.storeView;await ropsStoreChange(v.deploymentId,'Merge a duplicate',`Keeps ${id}. Its empty fields are filled from the duplicate, and the duplicate's source records are linked to it. The duplicate is then removed; this cannot be undone.`,'Merge',form=>({action:'merge',goldenDomain:v.name,goldenId:id,mergeGoldenId:formValue(form,'mergeGoldenId')}),()=>'Golden records merged',field('Golden ID of the duplicate',input('mergeGoldenId','','text','required maxlength="200"')))},

  async 'schedule-pause'(id){await ropsScheduleAction(id,'pause','Pause timer','The timer stops starting new jobs until resumed. Running jobs finish.','Pause')},
  async 'schedule-resume'(id){await ropsScheduleAction(id,'resume','Resume timer','The timer starts jobs again on its schedule, unless a blackout window is active.','Resume')},
  async 'schedule-run'(id){
    const [deploymentId,taskId]=ropsSplit(id);
    const body=`<p>Runs <b>${esc(taskId)}</b> once now on its Data Plane, independent of the schedule and of any pause.</p>`+ropsReason()+field('Give up if not started within (seconds)',input('expiresInSeconds','900','number','min="30" max="86400"'));
    const result=await prodDialog('Run timer now',body,{submit:'Run now',onSubmit:form=>prodJson(`/api/runtime-ops/schedules/${encodeURIComponent(deploymentId)}/${encodeURIComponent(taskId)}/run-now`,{reason:formValue(form,'reason'),expiresInSeconds:formNumber(form,'expiresInSeconds')})});
    if(result)await ropsAfter(result.agentLastSeenSeconds!=null&&result.agentLastSeenSeconds>120?'Queued. The agent is not polling; the run starts when it reconnects or the command expires.':'Run queued; see the Command queue tab for the result');
  },
  async 'schedule-maintenance'(deploymentId){
    const view=(rops.cache.schedules||[]).find(v=>v.deploymentId===deploymentId);if(!view)throw Error('Reload the page and try again');
    await prodJson(`/api/runtime-ops/schedules/${encodeURIComponent(deploymentId)}/settings`,{pauseDuringMaintenance:!view.pauseDuringMaintenance},'PUT');
    await ropsAfter(view.pauseDuringMaintenance?'Timers keep running during maintenance windows':'Timers pause during maintenance windows');
  },
  async 'blackout-new'(deploymentId){
    const view=(rops.cache.schedules||[]).find(v=>v.deploymentId===deploymentId);if(!view)throw Error('Reload the page and try again');
    const start=new Date(Date.now()+3600e3),end=new Date(Date.now()+7200e3);
    const body=field('Name',input('name','','text','required maxlength="120"'))+field('Type',select('type',[['once','Once (local time)'],['daily','Every week on chosen days (UTC)']],'once'))
      +`<fieldset class="rops-fieldset"><legend>Once</legend>${field('Starts',input('startsAt',prodLocal(start),'datetime-local'))}${field('Ends',input('endsAt',prodLocal(end),'datetime-local'),'At most 31 days.')}</fieldset>`
      +`<fieldset class="rops-fieldset"><legend>Weekly (UTC)</legend>${field('From (HH:MM)',input('dailyStart','22:00','text','pattern="[0-2][0-9]:[0-5][0-9]"'))}${field('To (HH:MM)',input('dailyEnd','02:00','text','pattern="[0-2][0-9]:[0-5][0-9]"'),'A window may cross midnight.')}${checklist('days',ROPS_DAYS.map((d,i)=>[String(i),d]),['0','1','2','3','4','5','6'])}</fieldset>`
      +field('Timers',checklist('starterIds',view.timers.map(t=>[t.taskId,t.name||t.taskId]),[]),'None ticked means every timer of this deployment.')+field('Reason',input('reason','','text','maxlength="500"'));
    const result=await prodDialog('New blackout window',body,{submit:'Create',wide:true,onSubmit:form=>{const type=formValue(form,'type');
      return prodJson(`/api/runtime-ops/schedules/${encodeURIComponent(deploymentId)}/blackouts`,{name:formValue(form,'name'),type,starterIds:formList(form,'starterIds'),reason:formValue(form,'reason'),
        ...(type==='once'?{startsAt:prodIso(formValue(form,'startsAt')),endsAt:prodIso(formValue(form,'endsAt'))}:{dailyStart:formValue(form,'dailyStart'),dailyEnd:formValue(form,'dailyEnd'),days:formList(form,'days').map(Number)})})}});
    if(result)await ropsAfter('Blackout window created');
  },
  async 'blackout-delete'(id){
    const [deploymentId,blackoutId]=ropsSplit(id);
    const result=await prodDialog('Delete blackout window','<p>The timers follow their normal schedule again.</p>',{submit:'Delete',onSubmit:()=>api(`/api/runtime-ops/schedules/${encodeURIComponent(deploymentId)}/blackouts/${encodeURIComponent(blackoutId)}`,{method:'DELETE'})});
    if(result)await ropsAfter('Blackout window deleted');
  },

  async 'runbook-view'(id){
    const r=(rops.cache.runbooks||[]).find(x=>x.id===id);if(!r)throw Error('Reload the page and try again');
    const steps=(r.steps||[]).length?`<ol class="rops-steps">${r.steps.map(s=>`<li>${esc(s)}</li>`).join('')}</ol>`:'<div class="empty">No manual steps.</div>';
    await prodDialog(r.name,`${r.description?`<p class="rops-description">${esc(r.description)}</p>`:''}<h3 class="rops-subtitle">Steps</h3>${steps}<h3 class="rops-subtitle">Automated actions</h3>`
      +ropsTable(['Action','Settings'],(r.actions||[]).map(a=>`<tr><td>${esc((ROPS_ACTIONS.find(([k])=>k===a.type)||[a.type,a.type])[1])}</td><td><small>${esc(a.type.endsWith('intake')?`kinds: ${(a.kinds||[]).join(', ')}`:a.type==='replay-failed'?`up to ${a.maxJobs} jobs from the last ${a.withinMinutes} min`:'')}</small></td></tr>`),'No automated actions.')
      +prodDetail([['Linked alert rules',esc((r.ruleIds||[]).join(', ')||'None')],['Runs automatically',esc(r.automatic?`Yes (cool-down ${r.cooldownSeconds} s, at most ${r.maxRunsPerHour}/hour)`:'No')]]),{wide:true});
  },
  async 'runbook-run'(id){
    const r=(rops.cache.runbooks||[]).find(x=>x.id===id);if(!r)throw Error('Reload the page and try again');const deployments=await ropsDeployments();
    const body=(r.deploymentId?'':field('Deployment',select('deploymentId',ropsDeploymentOptions(deployments,'Choose a deployment'),'','required')))+ropsReason()+checkbox('dryRun','Dry run: show what would happen without changing anything',false)
      +'<p class="notice">Restart is skipped while a change freeze is active. Each action is recorded in the audit trail.</p>';
    const result=await prodDialog(`Run runbook: ${r.name}`,body,{submit:'Run',onSubmit:form=>prodJson(`/api/runtime-ops/runbooks/${encodeURIComponent(id)}/run`,{deploymentId:r.deploymentId||formValue(form,'deploymentId')||null,reason:formValue(form,'reason'),dryRun:formChecked(form,'dryRun')})});
    if(result)await ropsAfter(`Runbook ${result.status.toLowerCase()}: ${result.actions.map(a=>`${a.type} ${a.status}`).join(', ')||'no actions'}`);
  },
  async 'runbook-new'(){await ropsRunbookDialog(null)},
  async 'runbook-edit'(id){const r=(rops.cache.runbooks||[]).find(x=>x.id===id);if(!r)throw Error('Reload the page and try again');await ropsRunbookDialog(r)},
  async 'runbook-delete'(id){
    const result=await prodDialog('Delete runbook','<p>The runbook and its alert links are removed. Past runs stay in the history and audit trail.</p>',{submit:'Delete',onSubmit:()=>api(`/api/runtime-ops/runbooks/${encodeURIComponent(id)}`,{method:'DELETE'})});
    if(result)await ropsAfter('Runbook deleted');
  },

  async 'command-cancel'(id){
    const result=await prodDialog('Cancel command','<p>The command has not reached the agent yet and will not run.</p>',{submit:'Cancel command',onSubmit:()=>prodJson(`/api/runtime-ops/commands/${encodeURIComponent(id)}/cancel`,{})});
    if(result)await ropsAfter('Command cancelled');
  },
};

async function ropsStoreMessages(action,label,text){
  const v=rops.storeView,ids=ropsSelected().map(([,id])=>id);if(!v||!ids.length){toast('Select messages first',true);return}
  await ropsStoreChange(v.deploymentId,`${label} ${ids.length} message(s)`,text,label,{action,storeName:v.name,messageIds:ids},r=>`${r.changed} message(s) ${action==='drop'?'dropped':'queued for delivery'}${r.skipped?`, ${r.skipped} skipped`:''}`);
}
async function ropsBulkIntake(deploymentId,action,title,text){
  const body=`<p>${esc(text)}</p>`+field('Starter kinds',checklist('kinds',ROPS_KINDS.filter(([k])=>k!=='timer'),['message','http']))+ropsReason();
  const result=await prodDialog(title,body,{submit:title,onSubmit:form=>prodJson(`/api/runtime-ops/intake/${encodeURIComponent(deploymentId)}/${action}`,{kinds:formList(form,'kinds'),reason:formValue(form,'reason')})});
  if(result)await ropsAfter(`${title}: revision ${result.revision}`);
}
async function ropsScheduleAction(id,action,title,text,submit){
  const [deploymentId,taskId]=ropsSplit(id);
  const result=await prodDialog(title,`<p>${esc(text)}</p>`+ropsReason(),{submit,onSubmit:form=>prodJson(`/api/runtime-ops/schedules/${encodeURIComponent(deploymentId)}/${encodeURIComponent(taskId)}/${action}`,{reason:formValue(form,'reason')})});
  if(result)await ropsAfter(`${submit}d ${taskId}`);
}
async function ropsRunbookDialog(existing){
  const r=existing||{name:'',description:'',steps:[],deploymentId:'',ruleIds:[],actions:[],automatic:false,cooldownSeconds:900,maxRunsPerHour:3,enabled:true};
  const deployments=await ropsDeployments();
  const rules=ropsTech()?await api('/api/production/alert-rules').catch(()=>[]):[];
  const actionTypes=(r.actions||[]).map(a=>a.type);const replay=(r.actions||[]).find(a=>a.type==='replay-failed')||{};const kinds=((r.actions||[]).find(a=>a.type.endsWith('intake'))||{}).kinds||['message','http'];
  const body=field('Name',input('name',r.name,'text','required maxlength="120"'))+field('Description',`<textarea name="description" rows="2" maxlength="4000">${esc(r.description)}</textarea>`)
    +field('Operator steps (one per line)',`<textarea name="steps" rows="5" maxlength="20000">${esc((r.steps||[]).join('\n'))}</textarea>`)
    +field('Deployment',select('deploymentId',ropsDeploymentOptions(deployments,'The alert\'s deployment or the one chosen at run time'),r.deploymentId||''))
    +(ropsTech()?field('Alert rules',checklist('ruleIds',rules.map(x=>[x.id,x.name]),r.ruleIds||[]),'The runbook is shown on these alerts; automatic runbooks run when they fire.'):'<p class="notice">Only the Technology Team can link runbooks to alert rules or make them automatic.</p>')
    +field('Automated actions',checklist('actions',ROPS_ACTIONS,actionTypes))+field('Intake kinds (pause and resume)',checklist('kinds',ROPS_KINDS,kinds))
    +field('Replay: at most this many jobs',input('maxJobs',replay.maxJobs??20,'number','min="1" max="50"'))+field('Replay: failed within the last minutes',input('withinMinutes',replay.withinMinutes??60,'number','min="1" max="10080"'))
    +(ropsTech()?checkbox('automatic','Run automatically when a linked alert fires',Boolean(r.automatic))+field('Cool-down seconds',input('cooldownSeconds',r.cooldownSeconds,'number','min="60" max="604800"'))+field('At most runs per hour',input('maxRunsPerHour',r.maxRunsPerHour,'number','min="1" max="60"')):'')
    +checkbox('enabled','Enabled',r.enabled!==false);
  const result=await prodDialog(existing?'Edit runbook':'New runbook',body,{submit:existing?'Save':'Create',wide:true,onSubmit:form=>{
    const selectedKinds=formList(form,'kinds');
    const payload={name:formValue(form,'name'),description:formValue(form,'description'),steps:form.elements.steps.value.split('\n').map(s=>s.trim()).filter(Boolean),
      deploymentId:formValue(form,'deploymentId')||null,ruleIds:formList(form,'ruleIds'),
      actions:formList(form,'actions').map(type=>({type,kinds:selectedKinds,maxJobs:formNumber(form,'maxJobs')||20,withinMinutes:formNumber(form,'withinMinutes')||60})),
      automatic:formChecked(form,'automatic'),cooldownSeconds:formNumber(form,'cooldownSeconds')||900,maxRunsPerHour:formNumber(form,'maxRunsPerHour')||3,enabled:formChecked(form,'enabled')};
    return existing?prodJson(`/api/runtime-ops/runbooks/${encodeURIComponent(existing.id)}`,payload,'PUT'):prodJson('/api/runtime-ops/runbooks',payload)}});
  if(result)await ropsAfter(existing?'Runbook saved':'Runbook created');
}

document.addEventListener('click',event=>{
  const button=event.target.closest('[data-rops]');if(!button||button.disabled)return;
  const handler=ROPS_ACTIONS_HANDLERS[button.dataset.rops];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target.closest('[data-rops-form]');if(!form)return;event.preventDefault();
  if(form.dataset.ropsForm==='jobs')Object.assign(rops.jobs,{deploymentId:formValue(form,'deploymentId'),status:formValue(form,'status'),kind:formValue(form,'kind'),q:formValue(form,'q'),deadLetter:formChecked(form,'deadLetter'),offset:0});
  if(form.dataset.ropsForm==='find')Object.assign(rops.find[form.dataset.key],{q:formValue(form,'q').trim(),problems:formChecked(form,'problems'),shown:ROPS_PAGE});
  if(form.dataset.ropsForm==='capacity')rops.window=formValue(form,'window')||'1h';
  if(form.dataset.ropsForm==='golden'){const v=rops.storeView;if(v)ropsStoreOpen(v.deploymentId,v.name,'golden',0,formValue(form,'q')).catch(error=>toast(error.message,true));return}
  if(form.dataset.ropsForm==='commands')rops.commandStatus=formValue(form,'status');
  ropsLoad();
});
// Live tabs refresh while visible; never while a dialog is open or a row is selected.
rops.timer=setInterval(()=>{if(state.view==='runtimeOps'&&(['overview','intake','schedules','capacity','commands'].includes(rops.tab)||['stores','golden'].includes(rops.tab)&&!rops.storeView)&&document.visibilityState==='visible'&&!document.querySelector('dialog[open]')&&!prodFilterEdited())ropsLoad()},15000);

pageMeta.runtimeOps=['RUN & DELIVER','Runtime operations','Failed-job replay, intake and schedule control, runbooks and capacity for running integration flows.'];
const previousRuntimeOpsRender=render;
render=function(){return state.view==='runtimeOps'?renderRuntimeOps():previousRuntimeOpsRender()};
