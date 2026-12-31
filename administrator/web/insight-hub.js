// Insight hub: troubleshooting and observability of running integration flows.
// Tabs: execution explorer, log search with live tail, dashboards, topology map,
// endpoint checks and usage/SLA reports. API: /api/insight/*.
// Every value from the API is rendered through esc(); actions use data-ih
// attributes and one delegated click handler (no inline script). Dialogs reuse
// prodDialog() from production.js (native <dialog> that fits the viewport, with
// a scrolling body and the action row always visible), so this file must load
// after production.js.
const ih={tab:'executions',serial:0,cache:{},
  exec:{correlationId:'',key:'',value:'',application:'',deploymentId:'',taskId:'',status:'',since:'',until:'',offset:0,limit:50},
  logs:{deploymentId:'',level:'',q:'',correlationId:'',taskId:'',since:'',until:'',limit:300,live:false,timer:null,entries:[],seen:new Set(),newest:''},
  dash:{window:'24h',deploymentId:''},topo:{dataPlaneId:''},report:{since:'',until:'',deploymentId:''}};
const IH_TABS=[['executions','Executions'],['logs','Logs'],['dashboards','Dashboards'],['topology','Topology'],['endpoints','Endpoints'],['reports','Reports']];
const IH_WINDOWS=[['1h','1 hour'],['6h','6 hours'],['24h','24 hours'],['7d','7 days'],['30d','30 days']];
const IH_LEVELS=[['','Any level'],['DEBUG','Debug and above'],['INFO','Info and above'],['WARNING','Warnings and errors'],['ERROR','Errors only']];
const IH_LIVE_MS=5000,IH_LIVE_KEEP=1000;
function ihTech(){return state.session?.teamId==='technology-team'}
function ihCanManage(){return ihTech()||(state.session?.roles||[]).includes('Application Manager')}
function ihButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-ih="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function ihTable(headers,rows,empty,caption=''){return rows.length?`<div class="prod-table-wrap"><table class="prod-table ih-table">${caption?`<caption class="ih-sr">${esc(caption)}</caption>`:''}<thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function ihNumber(value,digits=1){return value==null||value===''||Number.isNaN(Number(value))?'—':Number(value).toLocaleString(undefined,{maximumFractionDigits:digits})}
function ihMs(value){if(value==null)return '—';const n=Number(value);return n>=1000?`${ihNumber(n/1000,2)} s`:`${ihNumber(n,1)} ms`}
function ihPct(value){return value==null?'—':`${ihNumber(value,2)} %`}
function ihDeployments(){return (state.deployments||[]).filter(x=>x.state!=='UNDEPLOYED')}
function ihDeploymentOptions(blank='All deployments'){return [['',blank],...ihDeployments().map(x=>[x.id,`${x.application} · ${x.environment}`])]}
function ihApplicationOptions(){return [['','All applications'],...[...new Set(ihDeployments().map(x=>x.application))].sort().map(x=>[x,x])]}
function ihLevel(value){const text=String(value||'—');const tone={ERROR:'danger',CRITICAL:'danger',WARNING:'warn'}[text]||'';return `<span class="ih-level ${tone}">${esc(text)}</span>`}
function ihStop(){if(ih.logs.timer){clearInterval(ih.logs.timer);ih.logs.timer=null}ih.logs.live=false}
// Tracked fields (business keys) of a job. Unmasked values search for every job with the same value.
function ihKeys(fields,max=20){
  const list=(fields||[]).slice(0,max);if(!list.length)return '';
  const chips=list.map(f=>f.masked?`<span class="ih-key masked" title="Masked: only the last characters are kept">${esc(f.name)} = ${esc(f.value)}</span>`
    :`<button type="button" class="ih-key" data-ih="exec-key" data-key="${esc(f.name)}" data-value="${esc(f.value)}" title="${esc(`Find executions with ${f.name} = ${f.value}`)}">${esc(f.name)} = ${esc(f.value)}${f.truncated?'…':''}</button>`);
  return `<span class="ih-keys" aria-label="Business keys">${chips.join('')}${(fields||[]).length>max?`<small>+${(fields||[]).length-max} more</small>`:''}</span>`;
}

// ------------------------------------------------------------------- render
function renderInsight(){
  if(!IH_TABS.some(([id])=>id===ih.tab))ih.tab='executions';
  if(ih.tab!=='logs')ihStop();
  noAction();
  q('#content').innerHTML=`<div class="prod-tabs ih-tabs" role="tablist" aria-label="Insight hub">${IH_TABS.map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===ih.tab}" class="${id===ih.tab?'active':''}" data-ih="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="ihPanel" role="tabpanel"><div class="empty">Loading…</div></div>`;
  ihStats();ihLoad();
}
async function ihStats(){
  try{const o=await api('/api/insight/overview');if(state.view!=='insight')return;
    setStats([metric(ihNumber(o.jobs24h,0),'JOBS (24 H)',`${ihPct(o.errorRatePercent24h)} failed · p95 ${ihMs(o.p95Ms24h)}`),metric(ihNumber(o.openFailedJobs,0),'OPEN FAILED JOBS','Waiting for replay or a decision'),
      metric(`${o.metricsEnabled}/${o.deployments}`,'DEPLOYMENTS WITH TIMING','Activity timing feeds executions and dashboards'),metric(ihNumber(o.endpointsDown,0),'ENDPOINTS NOT UP','From the latest endpoint checks')]);
  }catch(error){if(state.view==='insight')setStats([])}
}
async function ihLoad(){
  const serial=++ih.serial;
  try{const html=await IH_RENDER[ih.tab]();if(serial===ih.serial&&state.view==='insight'&&q('#ihPanel')){q('#ihPanel').innerHTML=html;IH_AFTER[ih.tab]?.()}}
  catch(error){if(serial===ih.serial&&q('#ihPanel'))q('#ihPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}

const IH_RENDER={
  async executions(){
    const f=ih.exec;
    const r=await api('/api/insight/executions'+prodQuery({correlationId:f.correlationId,key:f.key,value:f.value,application:f.application,deploymentId:f.deploymentId,taskId:f.taskId,status:f.status,since:prodIso(f.since),until:prodIso(f.until),offset:f.offset,limit:f.limit}));
    ih.cache.executions=r.items;
    const form=`<form class="prod-filter ih-filter" data-ih-form="executions">${field('Correlation id',input('correlationId',f.correlationId,'search','maxlength="250" placeholder="Starts with…"'))}${field('Business key',input('key',f.key,'search','maxlength="64" placeholder="orderNumber"'),'A tracked field of the Task')}${field('Business value',input('value',f.value,'search','maxlength="201" placeholder="SO-1001 or SO-10*"'),'Exact (any case) or prefix*; masked: exact only')}${field('Application',select('application',ihApplicationOptions(),f.application))}${field('Deployment',select('deploymentId',ihDeploymentOptions(),f.deploymentId))}${field('Task',input('taskId',f.taskId,'text','maxlength="160"'))}${field('Status',select('status',[['','Any status'],['failed','Failed'],['succeeded','Succeeded']],f.status))}${field('From',input('since',f.since,'datetime-local'))}${field('To',input('until',f.until,'datetime-local'))}<button type="submit" class="primary">Search</button></form>`;
    const rows=r.items.map(x=>`<tr><td><b class="ih-mono">${esc(x.correlationId)}</b><small>${esc(x.taskId||'')}${x.source==='failed-job'?' · from failed-job capture':''}</small>${ihKeys(x.trackedFields,4)}</td><td>${esc(x.application||x.deploymentId)}<small>${esc(x.environment||'')} · ${esc(x.dataPlaneId||'')}</small></td><td>${status(x.status)}${x.failedJob?`<small>failed job ${esc(x.failedJob.status)}${x.failedJob.faultCode?` · ${esc(x.failedJob.faultCode)}`:''}</small>`:''}</td><td>${fmt(x.lastActivityAt)}<small>${x.firstActivityAt&&x.firstActivityAt!==x.lastActivityAt?`started ${fmt(x.firstActivityAt)}`:''}</small></td><td>${esc(ihNumber(x.activityCount,0))}<small>${esc(ihMs(x.activityTimeMs))}</small></td><td class="prod-row-actions">${ihButton('Open','exec-open',`${x.deploymentId}`,'',`data-correlation="${esc(x.correlationId)}"`)}</td></tr>`);
    const pager=`<div class="rops-pager ih-pager"><span>${esc(r.total?`${r.offset+1}–${Math.min(r.offset+r.limit,r.total)} of ${r.total}${r.truncated?'+':''}`:'0 executions')}</span>${ihButton('Previous','exec-page','prev','',r.offset<=0?'disabled':'')}${ihButton('Next','exec-page','next','',r.offset+r.limit>=r.total?'disabled':'')}</div>`;
    const note=r.trackedDeployments<r.visibleDeployments?`<p class="notice">Activity timing is on for ${esc(r.trackedDeployments)} of ${esc(r.visibleDeployments)} visible deployment(s). Switch it on in Applications → Manage → Activity timing to see every execution; failed jobs captured by the Python engine are shown either way.</p>`:'';
    return panel('Execution explorer','Every job across machines, by correlation id, business key (Task tracked fields), application, Task, status and time. Open one for its activity timeline, failed-job record and log lines.',form+note+ihTable(['Execution','Application','Status','Last activity','Activities','Actions'],rows,'No executions match.','Executions')+pager);
  },

  async logs(){
    const f=ih.logs;
    const form=`<form class="prod-filter ih-filter" data-ih-form="logs">${field('Deployment',select('deploymentId',ihDeploymentOptions(),f.deploymentId))}${field('Level',select('level',IH_LEVELS,f.level))}${field('Text',input('q',f.q,'search','maxlength="200" placeholder="Contains…"'))}${field('Correlation id',input('correlationId',f.correlationId,'search','maxlength="250"'))}${field('Task',input('taskId',f.taskId,'text','maxlength="160"'))}${field('From',input('since',f.since,'datetime-local'))}${field('To',input('until',f.until,'datetime-local'))}${field('Lines',select('limit',[['100','100'],['300','300'],['1000','1000']],String(f.limit)))}<button type="submit" class="primary">Search</button></form>`;
    const result=await api('/api/insight/logs'+ihLogQuery(f.limit));
    f.entries=result.entries;f.seen=new Set(result.entries.map(e=>e.id));f.newest=result.entries[0]?.time||'';
    const levels=Object.entries(result.levels||{}).map(([k,v])=>`${k} ${v}`).join(' · ');
    const tools=`<div class="ih-toolbar">${ihButton(f.live?'Stop live tail':'Start live tail','logs-live','',f.live?'danger':'',`aria-pressed="${f.live}"`)}${ihButton('Download NDJSON','logs-export','ndjson')}${ihButton('Download text','logs-export','txt')}<span class="ih-live" aria-live="polite">${f.live?`Live · refreshes every ${IH_LIVE_MS/1000} s`:''}</span></div>`;
    const sources=`<details class="ih-details"><summary>${esc(result.sources.length)} log source(s), ${esc(ihNumber(result.scannedLines,0))} lines scanned</summary>${ihTable(['Deployment','Instance','Source','Lines'],result.sources.map(s=>`<tr><td>${esc(s.application)} · ${esc(s.environment)}</td><td>${esc(s.instanceId)}</td><td>${esc(s.kind==='agent-tail'?'Agent tail (latest 200 lines)':s.kind==='worker-console'?'Worker console output (stdout/stderr)':'Worker log files (latest 2 MB, rotated files included)')}</td><td>${esc(s.lines)}</td></tr>`),'No log sources.')}</details>`;
    return panel('Log search',`Local worker logs and the tails agents send, across every visible deployment. Credentials, tokens and URL passwords are masked. ${result.total} match(es)${result.truncated?', newest shown':''}${levels?` · ${levels}`:''}`,form+tools+sources+`<div id="ihLogList" class="ih-log-list" role="log" aria-label="Log lines">${ihLogRows(f.entries)}</div>`);
  },

  async dashboards(){
    const f=ih.dash;
    const d=await api('/api/insight/dashboard'+prodQuery({window:f.window,deploymentId:f.deploymentId}));
    const t=d.totals;
    const form=`<form class="prod-filter ih-filter" data-ih-form="dashboards">${field('Window',select('window',IH_WINDOWS,f.window))}${field('Deployment',select('deploymentId',ihDeploymentOptions(),f.deploymentId))}<button type="submit" class="primary">Show</button></form>`;
    const kpis=`<div class="rops-kpis ih-kpis">${metric(ihNumber(t.jobs,0),'JOBS',`${ihNumber(t.perMinute,2)} per minute`)}${metric(ihPct(t.errorRatePercent),'ERROR RATE',`${ihNumber(t.failed,0)} failed`)}${metric(ihMs(t.p50Ms),'P50 LATENCY')}${metric(ihMs(t.p95Ms),'P95 LATENCY')}${metric(ihMs(t.p99Ms),'P99 LATENCY')}</div>`;
    const rows=d.deployments.map(x=>`<tr><td><b>${esc(x.application)}</b><small>${esc(x.environment)} · ${esc(x.dataPlaneId)}</small></td><td>${status(x.state)}${x.health?`<small>${esc(x.health)}</small>`:''}</td><td>${esc(ihNumber(x.jobs.jobs,0))}<small>${esc(ihNumber(x.perMinute,2))}/min</small></td><td>${esc(ihPct(x.jobs.errorRatePercent))}<small>${esc(x.openFailedJobs)} failed job(s) open</small></td><td>${esc(ihMs(x.jobs.p50Ms))} / ${esc(ihMs(x.jobs.p95Ms))} / ${esc(ihMs(x.jobs.p99Ms))}</td><td>${ihSpark(x.series)}</td><td class="prod-row-actions">${x.metricsEnabled?'':'<small>Timing off</small>'}${f.deploymentId===x.id?'':ihButton('Focus','dash-focus',x.id)}</td></tr>`);
    const tasks=d.tasks?panel('Tasks','Jobs per Task in the window',ihTable(['Task','Jobs','Error rate','p50','p95','Max'],d.tasks.map(x=>`<tr><td><b>${esc(x.taskId)}</b></td><td>${esc(ihNumber(x.jobs,0))}</td><td>${esc(ihPct(x.errorRatePercent))}</td><td>${esc(ihMs(x.p50Ms))}</td><td>${esc(ihMs(x.p95Ms))}</td><td>${esc(ihMs(x.maxMs))}</td></tr>`),'No jobs in this window.','Tasks')):'';
    const note=(d.metricsEnabled<d.visibleDeployments?`<p class="notice">Activity timing is on for ${esc(d.metricsEnabled)} of ${esc(d.visibleDeployments)} deployment(s); the others show no jobs.</p>`:'')+(d.seriesTruncated?'<p class="notice">This window holds more jobs than one chart can load: the numbers are exact, the trend lines show part of the jobs. Choose a shorter window for a full chart.</p>':'');
    return form+note+panel('Throughput, errors and latency',`${IH_WINDOWS.find(([k])=>k===d.window)?.[1]||d.window} · a job is the activities sharing one correlation id`,kpis+ihChart(d.series))
      +tasks+panel('Applications','Per deployment for the same window',ihTable(['Deployment','State','Jobs','Errors','p50 / p95 / p99','Trend',''],rows,'No deployments.','Applications'));
  },

  async topology(){
    const f=ih.topo;
    const t=await api('/api/insight/topology'+prodQuery({dataPlaneId:f.dataPlaneId}));ih.cache.topology=t;
    const planes=[['','All data planes'],...(t.dataPlanes||[]).map(p=>[p.id,p.name])];
    const form=`<form class="prod-filter ih-filter" data-ih-form="topology">${field('Data plane',select('dataPlaneId',planes,f.dataPlaneId))}<button type="submit" class="primary">Show</button>${ihCanManage()&&t.endpoints.length?ihButton('Check endpoints','endpoint-check-all'):''}</form>`;
    const endpoints=new Map(t.endpoints.map(e=>[e.id,e]));
    const planeCards=t.dataPlanes.map(p=>`<article class="ih-node plane" data-node="plane:${esc(p.id)}"><small>DATA PLANE</small><b>${esc(p.name)}</b>${status(p.status||'UNKNOWN')}</article>`).join('');
    const deployCards=t.deployments.map(d=>{const used=[...new Set(d.resources.flatMap(r=>r.endpointIds))];
      const starters=d.starters.map(s=>`<li class="ih-chip ${s.live?.breaker==='OPEN'?'danger':s.live?.paused||s.state==='STOPPED'?'warn':''}" title="${esc(s.eventType||s.kind)}">${esc(s.name)} <small>${esc(s.kind)}${s.live?` · ${esc(s.live.inFlight??0)} in flight${s.live.breaker&&s.live.breaker!=='CLOSED'?` · breaker ${esc(s.live.breaker)}`:''}`:''}</small></li>`).join('');
      const deployTime=d.resources.filter(r=>r.setAtDeployTime).map(r=>r.name);
      return `<article class="ih-node deployment" data-node="deployment:${esc(d.id)}" data-plane="plane:${esc(d.dataPlaneId)}" data-links="${esc(used.map(id=>`endpoint:${id}`).join(' '))}"><small>${esc(d.environment)} · ${esc(d.dataPlaneId)}</small><b>${esc(d.application)}</b><span>${status(d.state)} ${d.health?status(d.health):''} <small>${esc(d.instances)}/${esc(d.desiredInstances??'—')} workers</small></span>${starters?`<ul class="ih-chips" aria-label="Starter Tasks">${starters}</ul>`:''}${used.length?`<p class="ih-uses"><small>Uses: ${esc(used.map(id=>endpoints.get(id)?.key||id).join(', '))}</small></p>`:''}${deployTime.length?`<p class="ih-uses"><small>Set at deploy time: ${esc(deployTime.join(', '))}</small></p>`:''}${d.packageRead?'':'<p class="ih-uses"><small>Package not readable on the Control Plane</small></p>'}</article>`}).join('');
    const endpointCards=t.endpoints.map(e=>`<article class="ih-node endpoint ${esc(String(e.status).toLowerCase())}" data-node="endpoint:${esc(e.id)}"><small>${esc(e.resourceTypes.join(', ')||e.scheme)}</small><b class="ih-mono">${esc(e.host)}${e.port?`:${esc(e.port)}`:''}</b><span>${status(e.status)}${e.check?.latencyMs!=null?` <small>${esc(ihMs(e.check.latencyMs))}</small>`:''}</span>${e.check?.tls?.daysRemaining!=null?`<small>certificate ${esc(ihNumber(e.check.tls.daysRemaining,0))} day(s) left</small>`:''}</article>`).join('');
    const body=`<div class="ih-topology" id="ihTopology"><svg class="ih-links" aria-hidden="true" focusable="false"></svg><section aria-label="Data planes"><h3>Data planes</h3>${planeCards||'<div class="empty">None</div>'}</section><section aria-label="Deployments"><h3>Deployments and starters</h3>${deployCards||'<div class="empty">No deployments.</div>'}</section><section aria-label="External endpoints"><h3>External endpoints</h3>${endpointCards||'<div class="empty">No endpoints found in the deployed resources.</div>'}</section></div>`;
    return panel('Integration topology','Derived from deployed packages: starters, the connections each flow uses and where they point. Only scheme, host and port are shown.',form+body);
  },

  async endpoints(){
    const r=await api('/api/insight/endpoints');ih.cache.endpoints=r;
    const rows=r.endpoints.map(e=>{const c=e.check||{};const dots=(e.history||[]).slice(-12).map(h=>`<i class="ih-dot ${esc(String(h.status).toLowerCase())}" title="${esc(fmt(h.checkedAt))}: ${esc(h.status)}${h.latencyMs!=null?` ${esc(ihMs(h.latencyMs))}`:''}"></i>`).join('');
      return `<tr><td><b class="ih-mono">${esc(e.key)}</b><small>${esc(e.resourceTypes.join(', '))}</small></td><td>${esc(e.applications.join(', '))}</td><td>${status(e.status)}${c.error?`<small>${esc(c.error)}</small>`:''}</td><td>${esc(ihMs(c.latencyMs))}<small>${c.address?esc(c.address):''}</small></td><td>${c.tls?`${c.tls.verified?'Verified':'<b class="prod-bad">Not verified</b>'}<small>${c.tls.daysRemaining!=null?`${esc(ihNumber(c.tls.daysRemaining,0))} day(s) left`:esc(c.tls.error||'')}</small>`:'—'}</td><td>${fmt(c.checkedAt)}<span class="ih-dots" aria-label="Recent checks">${dots}</span></td><td class="prod-row-actions">${r.canCheck&&e.checkable?ihButton('Check','endpoint-check',e.id):''}</td></tr>`});
    const counts=Object.entries(r.byStatus||{}).map(([k,v])=>`${k} ${v}`).join(' · ');
    return panel('Endpoint health',`TCP reachability and TLS certificate of each external endpoint used by deployed resources, checked from the Control Plane host (timeout ${r.timeoutSeconds} s). ${r.intervalSeconds?`Checked automatically every ${Math.round(r.intervalSeconds/60)} min.`:'Automatic checks are off (MINA_ADMIN_ENDPOINT_CHECK_INTERVAL_SECONDS).'} ${counts}`,
      '<p class="notice">A Data Plane may reach systems the Control Plane cannot (and the reverse). Only scheme, host and port are contacted: no credentials or application data are sent.</p>'+ihTable(['Endpoint','Used by','Status','Latency','TLS','Last check',''],rows,'No endpoints found in the deployed resources.','Endpoints'),
      r.canCheck&&r.endpoints.length?ihButton('Check all','endpoint-check-all','','primary'):'');
  },

  async reports(){
    const f=ih.report;
    if(!f.since){const end=new Date(),start=new Date(end.getTime()-7*864e5);f.since=prodLocal(start);f.until=prodLocal(end)}
    const [schedules,stored]=await Promise.all([api('/api/insight/report-schedules'),api('/api/insight/reports?limit=50')]);ih.cache.schedules=schedules;
    let preview='';
    if(ih.cache.reportRequested){const r=await api('/api/insight/reports/usage'+ihReportQuery('json'));
      preview=ihTable(['Deployment','Jobs','Success','p50 / p95 / p99','Per hour','Availability','Open failed','SLOs'],r.deployments.map(x=>`<tr><td><b>${esc(x.application)}</b><small>${esc(x.environment)} · ${esc(x.dataPlaneId)}${x.metricsEnabled?'':' · timing off'}</small></td><td>${esc(ihNumber(x.jobs,0))}<small>${esc(ihNumber(x.failed,0))} failed</small></td><td>${esc(ihPct(x.successPercent))}</td><td>${esc(ihMs(x.p50Ms))} / ${esc(ihMs(x.p95Ms))} / ${esc(ihMs(x.p99Ms))}</td><td>${esc(ihNumber(x.jobsPerHour,2))}</td><td>${esc(ihPct(x.availabilityPercent))}</td><td>${esc(x.openFailedJobs)}</td><td>${x.slos.map(s=>`<small>${esc(s.name)} ${esc(s.objectivePercent)}%: ${s.met==null?'no data':s.met?'<span class="prod-ok">met</span>':'<b class="prod-bad">breached</b>'}</small>`).join('')||'—'}</td></tr>`),'No deployments.','Usage report')
        +`<p class="ih-total">Total: ${esc(ihNumber(r.totals.jobs,0))} jobs, ${esc(ihNumber(r.totals.failed,0))} failed, success ${esc(ihPct(r.totals.successPercent))}, ${esc(r.totals.slosBreached)} SLO(s) breached.</p>`}
    const form=`<form class="prod-filter ih-filter" data-ih-form="reports">${field('From',input('since',f.since,'datetime-local','required'))}${field('To',input('until',f.until,'datetime-local','required'))}${field('Deployment',select('deploymentId',ihDeploymentOptions(),f.deploymentId))}<button type="submit" class="primary">Show report</button>${ihButton('Download CSV','report-csv')}</form>`;
    const manage=ihCanManage();
    const scheduleRows=schedules.map(s=>`<tr><td><b>${esc(s.name)}</b><small>${esc(s.createdBy||'')}${s.technology?'':` · team ${esc(s.teamId)}`}</small></td><td>${esc(s.frequency==='weekly'?`Weekly on ${['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'][s.weekday]}`:'Daily')} ${esc(String(s.hourUtc).padStart(2,'0'))}:00 UTC<small>covers ${esc(s.periodDays||(s.frequency==='weekly'?7:1))} day(s)</small></td><td>${s.enabled?fmt(s.nextRunAt):'<em class="prod-tag">disabled</em>'}</td><td>${s.lastStatus?status(s.lastStatus):'—'}<small>${fmt(s.lastRunAt)}${s.lastError?` · ${esc(s.lastError)}`:''}</small></td><td>${esc((s.channelIds||[]).length)} channel(s)</td><td class="prod-row-actions">${manage?ihButton('Run now','schedule-run',s.id,'primary')+ihButton('Edit','schedule-edit',s.id)+ihButton('Delete','schedule-delete',s.id,'danger'):''}</td></tr>`);
    const storedRows=stored.map(r=>`<tr><td><b>${esc(r.name||'Report')}</b><small>${esc(r.trigger)} · ${esc(r.by||'')}</small></td><td>${fmt(r.since)}<small>to ${fmt(r.until)}</small></td><td>${esc(ihNumber(r.totals?.jobs,0))} jobs<small>${esc(ihPct(r.totals?.successPercent))} success · ${esc(r.totals?.slosBreached??0)} SLO(s) breached</small></td><td>${fmt(r.generatedAt)}</td><td class="prod-row-actions">${ihButton('Download CSV','report-download',r.id)}</td></tr>`);
    return panel('Usage and SLA report','Jobs, success rate, latency, availability, open failed jobs and SLO results per deployment for any range up to 92 days.',form+preview)
      +panel('Scheduled reports','Generated in the Control Plane at the hour (UTC); the Technology Team can also send a summary to notification channels.',ihTable(['Schedule','When','Next run','Last run','Notify',''],scheduleRows,'No schedules yet.','Report schedules'),manage?ihButton('New schedule','schedule-new','','primary'):'')
      +panel('Generated reports','The latest 200 reports are kept',ihTable(['Report','Range','Totals','Generated',''],storedRows,'No reports generated yet.','Generated reports'));
  },
};

const IH_AFTER={topology(){ihDrawLinks()}};

// ------------------------------------------------------------------ helpers
function ihLogQuery(limit,extra={}){const f=ih.logs;return prodQuery({deploymentId:f.deploymentId,level:f.level,q:f.q,correlationId:f.correlationId,taskId:f.taskId,since:prodIso(f.since),until:prodIso(f.until),limit,...extra})}
function ihReportQuery(format){const f=ih.report;return prodQuery({since:prodIso(f.since),until:prodIso(f.until),deploymentId:f.deploymentId,format})}
function ihLogRows(entries){
  if(!entries.length)return '<div class="empty">No log lines match. Logs appear once workers run; remote Data Planes send their latest lines with each report.</div>';
  return entries.map(e=>`<div class="ih-log ${esc(String(e.level||'').toLowerCase())}"><span class="ih-log-time">${esc(e.time?new Date(e.time).toLocaleString():'—')}${e.inferredTime?'*':''}</span>${ihLevel(e.level)}<span class="ih-log-source">${esc(e.application||'')}<small>${esc(e.instanceId||'')}</small></span><span class="ih-log-text">${e.correlationId?`<button type="button" class="ih-link" data-ih="log-correlation" data-id="${esc(e.correlationId)}" title="Show this execution's lines">${esc(e.correlationId)}</button> `:''}${esc(e.message||e.raw)}<details><summary>Raw line</summary><pre class="rops-pre">${esc(e.raw)}</pre></details></span></div>`).join('');
}
function ihSpark(series){const values=(series||[]).map(s=>Math.max(0,Number(s.jobs)||0)),peak=Math.max(1,...values);return `<span class="ih-spark" role="img" aria-label="${esc(`Jobs per interval, peak ${peak}`)}">${(series||[]).map(s=>`<i class="${Number(s.failed)?'failed':''}" style="--h:${Math.round(Math.max(0,Number(s.jobs)||0)*100/peak)}%"></i>`).join('')}</span>`}
function ihChart(series){
  if(!series?.length)return '<div class="empty">No data.</div>';
  const W=720,H=180,P=28,n=series.length,bw=(W-2*P)/n,peak=Math.max(1,...series.map(s=>Number(s.jobs)||0)),lat=Math.max(1,...series.map(s=>Number(s.p95Ms)||0));
  const bars=series.map((s,i)=>{const h=(Number(s.jobs)||0)/peak*(H-2*P),fh=(Number(s.failed)||0)/peak*(H-2*P),x=P+i*bw;return `<rect class="ih-bar" x="${x+1}" y="${H-P-h}" width="${Math.max(1,bw-2)}" height="${h}"><title>${esc(fmt(s.start))}: ${esc(ihNumber(s.jobs,0))} jobs, ${esc(ihNumber(s.failed,0))} failed, p95 ${esc(ihMs(s.p95Ms))}</title></rect>${fh?`<rect class="ih-bar failed" x="${x+1}" y="${H-P-fh}" width="${Math.max(1,bw-2)}" height="${fh}"></rect>`:''}`}).join('');
  const points=series.map((s,i)=>s.p95Ms==null?null:`${P+i*bw+bw/2},${H-P-(Number(s.p95Ms)/lat)*(H-2*P)}`).filter(Boolean).join(' ');
  const table=ihTable(['Interval start','Jobs','Failed','Per minute','Average','p95'],series.map(s=>`<tr><td>${fmt(s.start)}</td><td>${esc(ihNumber(s.jobs,0))}</td><td>${esc(ihNumber(s.failed,0))}</td><td>${esc(ihNumber(s.perMinute,2))}</td><td>${esc(ihMs(s.avgMs))}</td><td>${esc(ihMs(s.p95Ms))}</td></tr>`),'No data.','Series');
  return `<figure class="ih-chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`Jobs per interval (bars, peak ${peak}) with failed jobs and p95 latency (line, peak ${ihMs(lat)})`)}"><line class="ih-axis" x1="${P}" y1="${H-P}" x2="${W-P}" y2="${H-P}"></line>${bars}${points?`<polyline class="ih-line" points="${points}"></polyline>`:''}<text x="${P}" y="${P-10}" class="ih-label">${esc(`peak ${peak} jobs`)}</text><text x="${W-P}" y="${P-10}" class="ih-label end">${esc(`p95 up to ${ihMs(lat)}`)}</text></svg><figcaption><span class="ih-key jobs">Jobs</span><span class="ih-key failed">Failed</span><span class="ih-key p95">p95 latency</span></figcaption><details class="ih-details"><summary>Data table</summary>${table}</details></figure>`;
}
function ihDrawLinks(){
  const root=q('#ihTopology');if(!root)return;const svg=root.querySelector('svg.ih-links');const box=root.getBoundingClientRect();
  svg.setAttribute('width',root.scrollWidth);svg.setAttribute('height',root.scrollHeight);const lines=[];
  const anchor=(el,side)=>{const r=el.getBoundingClientRect();return [side==='right'?r.right-box.left:r.left-box.left,r.top-box.top+Math.min(28,r.height/2)]};
  const find=key=>root.querySelector(`[data-node="${CSS.escape(key)}"]`);
  root.querySelectorAll('.ih-node.deployment').forEach(node=>{
    const plane=find(node.dataset.plane);if(plane){const [x1,y1]=anchor(plane,'right'),[x2,y2]=anchor(node,'left');lines.push(`<path class="ih-edge plane" d="M${x1},${y1} C${(x1+x2)/2},${y1} ${(x1+x2)/2},${y2} ${x2},${y2}"></path>`)}
    for(const key of (node.dataset.links||'').split(' ').filter(Boolean)){const target=find(key);if(!target)continue;const [x1,y1]=anchor(node,'right'),[x2,y2]=anchor(target,'left');
      lines.push(`<path class="ih-edge ${esc([...target.classList].find(c=>['up','down','degraded','blocked','unchecked','unknown'].includes(c))||'')}" d="M${x1},${y1} C${(x1+x2)/2},${y1} ${(x1+x2)/2},${y2} ${x2},${y2}"></path>`)}
  });
  svg.innerHTML=lines.join('');
}
if(typeof window!=='undefined')window.addEventListener('resize',()=>{if(state.view==='insight'&&ih.tab==='topology')ihDrawLinks()});
async function ihLiveTick(){
  const f=ih.logs;if(!f.live||state.view!=='insight'||ih.tab!=='logs'||document.visibilityState!=='visible')return;
  try{const since=f.newest?new Date(new Date(f.newest).getTime()-1000).toISOString():'';
    const r=await api('/api/insight/logs'+ihLogQuery(200,since&&!f.since?{since}:{}));
    const fresh=r.entries.filter(e=>!f.seen.has(e.id));if(!fresh.length)return;
    fresh.forEach(e=>f.seen.add(e.id));f.entries=[...fresh,...f.entries].sort((a,b)=>String(b.time||'').localeCompare(String(a.time||''))).slice(0,IH_LIVE_KEEP);
    if(f.seen.size>IH_LIVE_KEEP*4)f.seen=new Set(f.entries.map(e=>e.id));
    f.newest=f.entries[0]?.time||f.newest;const list=q('#ihLogList');if(list)list.innerHTML=ihLogRows(f.entries);
  }catch(error){toast(`Live tail paused: ${error.message}`,true);ihStop();ihLoad()}
}

// ------------------------------------------------------------------ actions
const IH_HANDLERS={
  async tab(id){ih.tab=id;renderInsight()},
  async 'exec-page'(direction){const f=ih.exec;f.offset=Math.max(0,f.offset+(direction==='next'?f.limit:-f.limit));await ihLoad()},
  async 'exec-open'(deploymentId,button){await ihExecution(deploymentId,button.dataset.correlation,false)},
  async 'log-correlation'(id){Object.assign(ih.logs,{correlationId:id,q:'',level:'',offset:0});await ihLoad()},
  async 'logs-live'(){const f=ih.logs;if(f.live){ihStop()}else{f.live=true;f.timer=setInterval(ihLiveTick,IH_LIVE_MS)}await ihLoad()},
  async 'logs-export'(format){await prodDownload('/api/insight/logs/export'+ihLogQuery(10000,{format}),`mina-logs.${format==='ndjson'?'ndjson':'log'}`);toast('Log download started (recorded in the audit trail)')},
  async 'dash-focus'(id){ih.dash.deploymentId=id;await ihLoad()},
  async 'endpoint-check'(id){await ihCheck({endpointIds:[id]})},
  async 'endpoint-check-all'(){await ihCheck({})},
  async 'report-csv'(){const form=q('[data-ih-form="reports"]');if(form)ihReadReportForm(form);await prodDownload('/api/insight/reports/usage'+ihReportQuery('csv'),'mina-usage.csv')},
  async 'report-download'(id){await prodDownload(`/api/insight/reports/${encodeURIComponent(id)}/download`,'mina-report.csv')},
  async 'schedule-new'(){await ihScheduleDialog(null)},
  async 'schedule-edit'(id){const s=(ih.cache.schedules||[]).find(x=>x.id===id);if(!s)throw Error('Reload the page and try again');await ihScheduleDialog(s)},
  async 'schedule-delete'(id){const result=await prodDialog('Delete report schedule','<p>Reports already generated stay available until they age out.</p>',{submit:'Delete',onSubmit:()=>api(`/api/insight/report-schedules/${encodeURIComponent(id)}`,{method:'DELETE'})});if(result){toast('Schedule deleted');await ihLoad()}},
  async 'schedule-run'(id){const r=await prodJson(`/api/insight/report-schedules/${encodeURIComponent(id)}/run`,{});toast(`Report generated: ${r.totals.jobs} jobs`);await ihLoad()},
};
async function ihCheck(body){
  const r=await prodJson('/api/insight/endpoints/check',body);
  const values=Object.values(r.results||{});const down=values.filter(v=>v.status!=='UP').length;
  toast(`${r.checked} endpoint(s) checked${r.skippedRecent?`, ${r.skippedRecent} checked moments ago`:''}${down?`; ${down} not up`:''}`,Boolean(down));await ihLoad();ihStats();
}
async function ihExecution(deploymentId,correlationId,includeInput){
  const x=await api(`/api/insight/executions/${encodeURIComponent(deploymentId)}`+prodQuery({correlationId,includeInput:includeInput?'true':''}));
  const longest=Math.max(1,...x.activities.map(a=>Number(a.durationMs)||0));
  const timeline=ihTable(['Time','Task','Activity','Duration','Result'],x.activities.map(a=>`<tr><td>${fmt(a.time)}<small>${esc(a.instance||'')}</small></td><td>${esc(a.taskId)}</td><td><b>${esc(a.activityName||a.activityId)}</b><small>${esc(a.activityType||'')}${a.operation?` · ${esc(a.operation)}`:''}</small></td><td><span class="ih-duration" style="--w:${Math.max(2,Math.round((Number(a.durationMs)||0)*100/longest))}%"></span>${esc(ihMs(a.durationMs))}</td><td>${a.failed?status('FAILED'):status('OK')}</td></tr>`),x.metricsEnabled?'No activity timing recorded for this execution.':'Activity timing is off for this deployment; switch it on to record the timeline.','Activity timeline');
  const jobs=x.failedJobs.map(j=>`<section class="ih-failed"><h4>Failed job ${esc(j.id)} ${status(j.status)}</h4>${prodDetail([['Fault',`<b>${esc(j.fault?.faultCode||'')}</b> ${esc(j.fault?.message||'')}${j.fault?.activityId?`<small>at activity ${esc(j.fault.activityId)}</small>`:''}`],['Starter',esc(`${j.taskName||j.taskId} (${j.kind})`)],['Failed',fmt(j.failedAt)],['Replays',esc((j.replays||[]).map(r=>`${r.status} by ${r.requestedBy||''}`).join(', ')||'None')]])}
    ${j.inputSnapshot!==undefined?`<h4>Input snapshot (credential-like values masked)</h4><pre class="rops-pre">${esc(JSON.stringify(j.inputSnapshot,null,2))}</pre>`:j.hasInput?ihButton('Show redacted input','exec-input',deploymentId,'',`data-correlation="${esc(correlationId)}"`):'<p><small>The input was not kept.</small></p>'}
    ${x.canReplay&&j.hasInput&&!j.inputTruncated&&j.status!=='REPLAY_QUEUED'?ihButton('Resubmit (replay)','exec-replay',`${deploymentId}/${j.id}`,'primary'):''}</section>`).join('');
  const logs=x.logs.length?`<div class="ih-log-list compact">${ihLogRows(x.logs)}</div>`:'<div class="empty">No log lines carry this correlation id in the retained tails.</div>';
  const body=prodDetail([['Application',esc(`${x.application} · ${x.environment} · ${x.dataPlaneId}`)],['Correlation id',`<span class="ih-mono">${esc(x.correlationId)}</span>`],['Status',status(x.status)],['Activity time',esc(ihMs(x.activityTimeMs))],['First / last activity',`${fmt(x.firstActivityAt)} – ${fmt(x.lastActivityAt)}`],...((x.trackedFields||[]).length?[['Business keys',ihKeys(x.trackedFields)]]:[])])
    +`<h3 class="rops-subtitle">Activity timeline</h3>${timeline}${jobs?`<h3 class="rops-subtitle">Failed-job record</h3>${jobs}`:''}<h3 class="rops-subtitle">Log lines</h3>${logs}`;
  await prodDialog(`Execution ${correlationId}`,body,{wide:true});
}
Object.assign(IH_HANDLERS,{
  async 'exec-key'(_id,button){
    document.querySelector('dialog.prod-dialog[open]')?.close();
    Object.assign(ih.exec,{key:button.dataset.key||'',value:button.dataset.value||'',correlationId:'',offset:0});ih.tab='executions';
    if(state.view==='insight')renderInsight();else await ihLoad();
  },
  async 'exec-input'(deploymentId,button){document.querySelector('dialog.prod-dialog[open]')?.close();await ihExecution(deploymentId,button.dataset.correlation,true)},
  async 'exec-replay'(id){
    const index=id.indexOf('/'),deploymentId=id.slice(0,index),jobId=id.slice(index+1);document.querySelector('dialog.prod-dialog[open]')?.close();
    const result=await prodDialog('Resubmit failed job',`<p>Replays job <b>${esc(jobId)}</b> with its original input as a new job, through the runtime command queue (at most once).</p>`+field('Reason (recorded in the audit trail)','<input name="reason" required minlength="3" maxlength="500">'),
      {submit:'Queue replay',onSubmit:form=>prodJson('/api/runtime-ops/failed-jobs/replay',{deploymentId,jobIds:[jobId],reason:formValue(form,'reason')})});
    if(result)toast(result.queued.length?'Replay queued; follow it in Runtime operations → Command queue':`Not queued: ${result.skipped.map(s=>s.reason).join('; ')}`,!result.queued.length);
  },
});
function ihReadReportForm(form){Object.assign(ih.report,{since:formValue(form,'since'),until:formValue(form,'until'),deploymentId:formValue(form,'deploymentId')})}
async function ihScheduleDialog(existing){
  const s=existing||{name:'',frequency:'daily',hourUtc:6,weekday:0,periodDays:null,deploymentIds:[],channelIds:[],enabled:true};
  const channels=ihTech()?await api('/api/production/notification-channels').catch(()=>[]):[];
  const body=field('Name',input('name',s.name,'text','required maxlength="120"'))+field('Frequency',select('frequency',[['daily','Daily'],['weekly','Weekly']],s.frequency))
    +field('Hour (UTC)',input('hourUtc',s.hourUtc,'number','min="0" max="23" required'))+field('Weekday (weekly)',select('weekday',['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'].map((d,i)=>[String(i),d]),String(s.weekday)))
    +field('Days covered',input('periodDays',s.periodDays??'','number','min="1" max="31"'),'Empty: 1 day for daily, 7 days for weekly reports.')
    +field('Deployments',checklist('deploymentIds',ihDeployments().map(x=>[x.id,`${x.application} · ${x.environment}`]),s.deploymentIds||[]),'None ticked means every deployment you can see.')
    +(ihTech()?field('Notification channels',checklist('channelIds',channels.map(c=>[c.id,`${c.name} (${c.type})`]),s.channelIds||[]),'A summary (totals only) is sent; the CSV stays in the Control Plane.'):'')
    +checkbox('enabled','Enabled',s.enabled!==false);
  const result=await prodDialog(existing?'Edit report schedule':'New report schedule',body,{submit:existing?'Save':'Create',wide:true,onSubmit:form=>{
    const payload={name:formValue(form,'name'),frequency:formValue(form,'frequency'),hourUtc:formNumber(form,'hourUtc')??6,weekday:Number(formValue(form,'weekday')||0),
      periodDays:formNumber(form,'periodDays'),deploymentIds:formList(form,'deploymentIds'),channelIds:formList(form,'channelIds'),enabled:formChecked(form,'enabled')};
    return existing?prodJson(`/api/insight/report-schedules/${encodeURIComponent(existing.id)}`,payload,'PUT'):prodJson('/api/insight/report-schedules',payload)}});
  if(result){toast(existing?'Schedule saved':'Schedule created');await ihLoad()}
}

document.addEventListener('click',event=>{
  const button=event.target.closest('[data-ih]');if(!button||button.disabled)return;
  const handler=IH_HANDLERS[button.dataset.ih];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target.closest('[data-ih-form]');if(!form)return;event.preventDefault();
  const kind=form.dataset.ihForm;
  if(kind==='executions')Object.assign(ih.exec,{correlationId:formValue(form,'correlationId'),key:formValue(form,'key'),value:formValue(form,'value'),application:formValue(form,'application'),deploymentId:formValue(form,'deploymentId'),taskId:formValue(form,'taskId'),status:formValue(form,'status'),since:formValue(form,'since'),until:formValue(form,'until'),offset:0});
  if(kind==='logs')Object.assign(ih.logs,{deploymentId:formValue(form,'deploymentId'),level:formValue(form,'level'),q:formValue(form,'q'),correlationId:formValue(form,'correlationId'),taskId:formValue(form,'taskId'),since:formValue(form,'since'),until:formValue(form,'until'),limit:Number(formValue(form,'limit')||300)});
  if(kind==='dashboards')Object.assign(ih.dash,{window:formValue(form,'window')||'24h',deploymentId:formValue(form,'deploymentId')});
  if(kind==='topology')ih.topo.dataPlaneId=formValue(form,'dataPlaneId');
  if(kind==='reports'){ihReadReportForm(form);ih.cache.reportRequested=true}
  ihLoad().catch(error=>toast(error.message,true));
});
// Leaving the view stops the live tail; dashboards and endpoints refresh while visible.
q('#nav')?.addEventListener('click',()=>{if(state.view!=='insight')ihStop()});
setInterval(()=>{if(state.view==='insight'&&['dashboards','endpoints','topology'].includes(ih.tab)&&document.visibilityState==='visible'&&!document.querySelector('dialog[open]')&&!prodFilterEdited())ihLoad()},30000);

pageMeta.insight=['OBSERVE','Insight hub','Find executions, search and tail logs, watch throughput and latency, see the integration map, check endpoints and export usage reports.'];
const previousInsightRender=render;
render=function(){return state.view==='insight'?renderInsight():previousInsightRender()};
