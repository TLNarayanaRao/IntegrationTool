// Application Monitoring: the Starter Tasks of each deployed application with Start and Stop, and its
// execution times. API: /api/monitoring/*; Start and Stop use the routes of the Applications page, so
// roles, freezes and the audit trail apply. Must load after insight-hub.js and before deep-links.js.
// Every API value goes through esc(); actions use data-am and one delegated listener.
const am={selected:'',window:'24h',query:'',find:'',serial:0,loading:0,data:null,busy:false};
const AM_SECONDS=15;
const AM_KINDS={timer:'Timer',http:'HTTP',message:'Messages',direct:'Runs once at start'};
// The opened application is part of the address (see deep-links.js).
const amLink={get tab(){return am.selected},set tab(id){am.selected=id}};
function amButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-am="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function amNumber(value){return ihNumber(value,3)}
function amTime(value){return value?fmt(value):'—'}
function amStatus(value,tone=''){return tone?`<em class="prod-tag ${tone}">${esc(value)}</em>`:status(value)}
function amWindow(){return IH_WINDOWS.find(([id])=>id===am.window)?.[1]||am.window}

function renderMonitoring(){
  noAction();
  if(!q('#amPanel')||am.shown!==am.selected)q('#content').innerHTML='<div id="amPanel"><div class="empty">Loading…</div></div>';
  amLoad();
}
/* quiet: the regular refresh. It keeps what is shown when an answer fails. */
async function amLoad(quiet=false){
  if(quiet&&am.loading)return; // a slow answer must arrive: a new request each time would drop every one
  const serial=am.loading=++am.serial,id=am.selected;
  try{
    const data=await api(`/api/monitoring/applications${id?`/${encodeURIComponent(id)}`:''}`+prodQuery({window:am.window}));
    if(serial!==am.serial||state.view!=='applicationMonitoring'||!q('#amPanel'))return;
    if(quiet&&amTyping())return;
    am.data=data;amShow();
  }catch(error){
    if(serial!==am.serial||quiet||!q('#amPanel'))return;
    if(id&&error.status===404){am.selected='';toast('This application is no longer deployed.',true);return amLoad()}
    setStats([]);q('#amPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>${amButton('Try again','refresh')}`;
  }finally{if(am.loading===serial)am.loading=0}
}
function amTyping(){return !!document.activeElement?.matches?.('#amPanel input,#amPanel select')}
function amShow(){
  const open=[...document.querySelectorAll('#amPanel details[open]')].map(x=>x.dataset.amOpen),scroll=typeof scrollY==='number'?scrollY:0;am.shown=am.selected;
  q('#amPanel').innerHTML=am.selected?amApplication(am.data):amList(am.data);
  document.querySelectorAll('#amPanel details[data-am-open]').forEach(x=>{if(open.includes(x.dataset.amOpen))x.open=true});
  if(scroll&&typeof window!=='undefined')window.scrollTo(0,scroll);
}
function amFilter(extra=''){return `<form class="prod-filter ih-filter" data-am-form="filter">${field('Period',select('window',IH_WINDOWS,am.window))}${extra}</form>`}

function amList(data){
  const t=data.totals,all=data.applications;
  setStats([metric(all.length,'APPLICATIONS',`${all.filter(x=>x.state==='RUNNING').length} running`),metric(all.reduce((sum,x)=>sum+x.starters,0),'STARTER TASKS',`${all.reduce((sum,x)=>sum+x.startersStopped,0)} stopped`),
    metric(ihNumber(t.jobs,0),'RUNS',`${ihPct(t.errorRatePercent)} failed`),metric(ihMs(t.p95Ms),'P95 EXECUTION TIME')]);
  const words=am.query.toLowerCase().split(/\s+/).filter(Boolean);
  const shown=all.filter(x=>{const text=`${x.application} ${x.environment} ${x.packageId} ${teamName(x.teamId)} ${planeName(x.dataPlaneId)} ${x.state}`.toLowerCase();return words.every(word=>text.includes(word))});
  const rows=shown.map(x=>`<tr><td><b>${esc(x.application)}</b><small>${esc(x.packageId)}${ihTech()?` · ${esc(teamName(x.teamId))}`:''}</small></td><td>${esc(x.environment)}<small>${esc(planeName(x.dataPlaneId))}</small></td><td>${status(x.state)}<small>${esc(x.health)}</small></td><td>${esc(x.starters)}<small>${x.startersStopped?`${esc(x.startersStopped)} stopped`:x.starters?'all started':''}${x.reconnecting?` · <b class="prod-bad">${esc(x.reconnecting)} without connection</b>`:''}</small></td>${x.metricsEnabled||x.jobs.jobs?`<td>${esc(ihNumber(x.jobs.jobs,0))}<small>${esc(ihNumber(x.jobs.failed,0))} failed</small></td><td>${esc(ihMs(x.jobs.p50Ms))}<small>P95 ${esc(ihMs(x.jobs.p95Ms))}</small></td>`:'<td colspan="2"><small>Execution times are off</small></td>'}<td class="prod-row-actions">${amButton('Open','open',x.id,'primary',`aria-label="Open ${esc(x.application)} ${esc(x.environment)}"`)}</td></tr>`);
  return panel('Applications','Open an application to see and control its starter tasks and to read its execution times.',amFilter(field('Find',input('query',am.query,'search','maxlength="120" placeholder="Name, environment, team…"')))
    +ihTable(['Application','Environment','State','Starter tasks','Runs','Median time',''],rows,all.length?'No application matches.':'No application is deployed yet.','Applications'),amButton('Refresh','refresh'));
}

function amStarters(x){
  const running=x.state==='RUNNING';
  const rows=x.starters.map(s=>{const on=s.state!=='STOPPED',l=s.live||{},j=s.jobs||{};
    const now=!on?amStatus('STOPPED'):!running?amStatus('starts with the application','warn'):s.lostSeconds!=null?amStatus('NO CONNECTION','danger'):l.paused?amStatus('intake paused','warn'):l.breaker==='OPEN'?amStatus('circuit open','danger'):amStatus('STARTED');
    const detail=s.lostSeconds!=null&&on?`for ${esc(deskDuration(s.lostSeconds))}; it tries again by itself`:on&&l.inFlight?`${esc(l.inFlight)} in progress`:'';
    return `<tr><td><b>${esc(s.name)}</b><small>${esc(AM_KINDS[s.kind]||s.kind)}${s.eventType?` · ${esc(s.eventType)}`:''}</small></td><td>${now}<small>${detail}</small></td><td>${esc(amTime(l.lastJobAt))}${l.nextRunAt?`<small>next ${esc(amTime(l.nextRunAt))}</small>`:''}</td><td>${esc(j.jobs!=null?ihNumber(j.jobs,0):'—')}<small>${j.failed?`<b class="prod-bad">${esc(ihNumber(j.failed,0))} failed</b>`:''}</small></td><td>${esc(ihMs(j.p50Ms))}<small>P95 ${esc(ihMs(j.p95Ms))}</small></td><td class="prod-row-actions">${x.canManage?amButton(on?'Stop':'Start',on?'starter-stop':'starter-start',s.taskId,on?'danger':'primary',`aria-label="${on?'Stop':'Start'} ${esc(s.name)}"${am.busy?' disabled':''}`):''}</td></tr>`});
  const why=x.canManage?'':'<p class="notice">You can see the starter tasks. Starting and stopping them needs the role Application Manager.</p>';
  return panel('Starter tasks',running?'Stop one to keep it from starting new runs. The others keep their state.':'The application does not run. What you choose here applies when it starts.',why
    +ihTable(['Starter task','Now','Last run','Runs','Median time',''],rows,'The package of this application has no starter tasks.','Starter tasks'));
}
function amWorkers(x){
  if(!x.workers.length)return '';
  return panel('Workers','CPU is the average since the worker started.',ihTable(['Worker','State','Started','CPU','Memory','Threads'],x.workers.map(w=>`<tr><td><b>${esc(w.instanceId)}</b><small>PID ${esc(w.pid??'—')}</small></td><td>${status(w.state)}</td><td>${esc(amTime(w.startedAt))}</td><td>${w.averageCpuPercent==null?'—':`${esc(ihNumber(w.averageCpuPercent,1))} %`}</td><td>${w.rssBytes==null?'—':`${esc(ihNumber(w.rssBytes/1048576,0))} MB`}</td><td>${esc(w.threadCount??'—')}</td></tr>`),'','Workers'));
}
function amActivities(x){
  const words=am.find.toLowerCase().split(/\s+/).filter(Boolean),shown=x.activities.filter(a=>{const text=`${a.activityName} ${a.taskName} ${a.activityType} ${a.operation}`.toLowerCase();return words.every(word=>text.includes(word))});
  const top=shown.slice(0,20),peak=Math.max(...top.map(a=>a.totalMs),0.001);
  const bars=top.length?`<ul class="am-bars" aria-label="Slowest activities by total time">${top.map(a=>`<li><span title="${esc(a.taskName)}">${esc(a.activityName)}</span><i aria-hidden="true"><b style="width:${Math.max(.5,a.totalMs/peak*100).toFixed(1)}%"></b></i><em>${esc(ihMs(a.totalMs))}</em></li>`).join('')}</ul>`:'';
  const rows=shown.map(a=>`<tr><td><b>${esc(a.activityName)}</b><small>${esc(a.operation||a.activityType)}</small></td><td>${esc(a.taskName)}</td><td>${esc(ihNumber(a.count,0))}</td><td>${a.failed?`<b class="prod-bad">${esc(ihNumber(a.failed,0))}</b>`:'0'}</td>${[a.totalMs,a.averageMs,a.minMs,a.maxMs,a.p95Ms].map(value=>`<td>${esc(amNumber(value))}</td>`).join('')}</tr>`);
  return panel('Activity times',`The same numbers as Execution analytics in the Studio, for ${amWindow()}. A Call Sub Task includes the time of the task that it calls.`,`<form class="prod-filter ih-filter" data-am-form="find">${field('Find activity',input('find',am.find,'search','maxlength="120" placeholder="Name, task or type"'))}</form>`
    +(x.activitiesTruncated?'<p class="notice">Showing the 200 activities with the highest total time. The CSV file has every call.</p>':'')+bars
    +ihTable(['Activity','Task','Calls','Failures','Total ms','Mean ms','Min ms','Max ms','P95 ms'],rows,'No activity matches.','Activity times'),amButton('Download CSV','csv'));
}
function amRuns(x){
  const runs=[...x.runs].reverse(),peak=Math.max(...runs.map(r=>r.elapsedMs||0),0.001),W=720,H=120,bw=runs.length?(W-20)/runs.length:0;
  const chart=runs.length?`<figure class="ih-chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`Time of the latest ${runs.length} runs, oldest first, at most ${ihMs(peak)}`)}">${runs.map((r,i)=>{const h=Math.max(1,(r.elapsedMs||0)/peak*(H-20));return `<rect class="ih-bar ${r.failed?'failed':''}" x="${(10+i*bw).toFixed(1)}" y="${(H-10-h).toFixed(1)}" width="${Math.max(2,Math.min(40,bw-3)).toFixed(1)}" height="${h.toFixed(1)}"><title>${esc(fmt(r.endedAt))}: ${esc(ihMs(r.elapsedMs))}${r.failed?', failed':''}</title></rect>`}).join('')}</svg><figcaption>Oldest first · longest ${esc(ihMs(peak))}</figcaption></figure>`:'';
  const rows=x.runs.map(r=>`<tr><td>${esc(fmt(r.endedAt))}<small class="ih-mono">${esc(r.correlationId)}</small></td><td>${esc(r.taskName)}</td><td>${r.failed?amStatus('FAILED'):amStatus('COMPLETED')}</td><td>${esc(ihMs(r.elapsedMs))}</td><td>${esc(ihNumber(r.activities,0))}<small>${esc(ihMs(r.activityTimeMs))} in activities</small></td><td class="prod-row-actions">${amButton('Show times','run',r.correlationId,'',`aria-label="Show the activity times of the run ${esc(r.correlationId)}"`)}</td></tr>`);
  return panel('Latest runs','The newest 30 runs of the period. The time goes from the first to the last activity.',chart+ihTable(['Ended','Task','Result','Time','Activities',''],rows,'No runs in this period.','Latest runs'));
}
function amApplication(x){
  const t=x.totals;
  setStats([metric(ihNumber(t.jobs,0),'RUNS',`${ihNumber(t.failed,0)} failed · ${ihPct(t.errorRatePercent)}`),metric(ihMs(t.p50Ms),'MEDIAN TIME',`P95 ${ihMs(t.p95Ms)} · P99 ${ihMs(t.p99Ms)}`),
    metric(ihNumber(t.activities,0),'ACTIVITY CALLS',`${ihMs(t.activityTimeMs)} in total`),metric(`${x.instances}/${x.desiredInstances}`,'WORKERS',x.health)]);
  const head=`<div class="am-head">${amButton('← All applications','back')}<div><h2>${esc(x.application)}</h2><small>${esc(x.environment)} · ${esc(x.packageId)} · ${esc(planeName(x.dataPlaneId))} · ${esc(teamName(x.teamId))}</small></div>${status(x.state)}${amFilter()}${amButton('Refresh','refresh')}</div>`;
  const off=x.metricsEnabled?'':x.metricsSupported?`<p class="notice am-off"><span>Execution times are not collected for this application.${x.canManage?'':' An Application Manager can switch them on.'}</span>${x.canManage?amButton('Collect execution times','collect','on','primary'):''}</p>`:'<p class="notice">Execution times are available for applications on a host. This one runs on a platform that does not send them.</p>';
  const metrics=t.activities?panel('Runs and execution time',`${amWindow()} · bars are runs, the line is the P95 time`,(x.seriesTruncated?'<p class="notice">There are more runs than one chart can load: the numbers are exact, the chart shows a part. Choose a shorter period.</p>':'')+ihChart(x.series))+amActivities(x)+amRuns(x)
    :x.metricsEnabled?panel('Execution times',amWindow(),'<div class="empty">No runs in this period. New runs appear within a minute.</div>'):'';
  const pause=x.metricsEnabled&&x.canManage?`<p class="am-foot">${amButton('Stop collecting execution times','collect','off')} <small>Times are kept for 30 days.</small></p>`:'';
  return head+amStarters(x)+off+metrics+amWorkers(x)+pause;
}

async function amStarterChange(taskId,action){
  const x=am.data,starter=x?.starters?.find(s=>s.taskId===taskId);if(!starter||am.busy)return;
  const start=action==='start',title=start?'Start':'Stop';
  const effect=x.state==='RUNNING'?`<p>The other starter tasks of <b>${esc(x.application)}</b> keep running.${start?'':' Runs in progress get time to finish.'}</p><p><small>An application exported with an older MINA version restarts its workers instead.</small></p>`:'<p>The application does not run. This applies when it starts.</p>';
  const id=x.id,done=await prodDialog(`${title} ${starter.name}`,effect,{submit:title,onSubmit:async()=>{am.busy=true;try{return await api(`/api/deployments/${encodeURIComponent(id)}/starters/${encodeURIComponent(taskId)}/${action}`,{method:'POST'})}finally{am.busy=false}}});
  if(!done)return;
  toast(`${starter.name} is ${start?'started':'stopped'}`);
  await load();
}
const AM_ACTIONS={
  open(id){am.selected=id;am.find='';renderMonitoring()},
  back(){am.selected='';renderMonitoring()},
  refresh(){return amLoad()},
  'starter-start':id=>amStarterChange(id,'start'),
  'starter-stop':id=>amStarterChange(id,'stop'),
  async collect(to){const id=am.selected;await prodJson(`/api/deployments/${encodeURIComponent(id)}/activity-metrics`,{enabled:to==='on'},'PUT');toast(to==='on'?'Execution times are collected from now on':'Execution times are no longer collected');await amLoad()},
  csv(){const since=am.data?.since?.slice(0,10)||'';return prodDownload(`/api/deployments/${encodeURIComponent(am.selected)}/activity-metrics`+prodQuery({format:'csv',start:since}),'execution-times.csv')},
  async run(correlationId){
    const r=await api(`/api/monitoring/applications/${encodeURIComponent(am.selected)}/run`+prodQuery({correlationId})),peak=Math.max(...r.activities.map(a=>a.durationMs),0.001);
    await prodDialog('Activity times of a run',`<p class="ih-mono">${esc(r.correlationId)}</p><ol class="am-timeline">${r.activities.map(a=>`<li><span><b>${esc(a.activityName)}</b><small>${esc(a.taskName)} · ${esc(fmt(a.time))}</small></span><i aria-hidden="true"><b class="${a.failed?'failed':''}" style="width:${Math.max(.5,a.durationMs/peak*100).toFixed(1)}%"></b></i><em>${esc(ihMs(a.durationMs))}${a.failed?' · failed':''}</em></li>`).join('')}</ol>`,{wide:true});
  },
};
document.addEventListener('click',event=>{
  const button=event.target.closest?.('[data-am]');if(!button)return;
  Promise.resolve(AM_ACTIONS[button.dataset.am]?.(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{if(event.target?.matches?.('[data-am-form]'))event.preventDefault()});
document.addEventListener('change',event=>{if(event.target?.matches?.('[data-am-form] [name=window]')){am.window=event.target.value;amLoad()}});
document.addEventListener('input',event=>{
  const box=event.target;if(!box?.matches?.('[data-am-form] [name=query],[data-am-form] [name=find]'))return;
  am[box.name]=box.value;const at=box.selectionStart;amShow();
  const next=q(`[data-am-form] [name=${box.name}]`);if(next){next.focus();next.setSelectionRange?.(at,at)}
});
/* Not while something is typed, chosen or confirmed. */
setInterval(()=>{if(state.view==='applicationMonitoring'&&document.visibilityState==='visible'&&!am.busy&&!document.querySelector('dialog[open]')&&!amTyping())void amLoad(true)},AM_SECONDS*1000);

pageMeta.applicationMonitoring=['OPERATE','Application Monitoring','Starter tasks and execution times of every deployed application.'];
const previousMonitoringRender=render;
render=function(){return state.view==='applicationMonitoring'?renderMonitoring():previousMonitoringRender()};
