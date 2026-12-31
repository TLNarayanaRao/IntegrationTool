// Delivery console: CI/CD releases, DORA delivery metrics, runtime residue left after
// stop/undeploy, package retention, and CI / Prometheus integration help.
// API: /api/releases, /api/delivery/*, /api/metrics/prometheus. Every value from the API is
// rendered through esc(); links only for http(s) URLs. Actions use data-dlv attributes and one
// delegated click handler (no inline script). Dialogs reuse prodDialog() and the form helpers
// from production.js (viewport-sized, scrollable body, actions always visible), so this file
// must load after production.js.
const dlv={tab:'releases',serial:0,cache:{},metrics:{days:30,environment:''},releases:{status:'',environment:''}};
const DLV_TABS=[['releases','Releases'],['metrics','Delivery metrics'],['residue','Runtime residue'],['retention','Package retention'],['integrations','CI & monitoring']];
const DLV_OPEN=['PENDING_APPROVAL','IN_PROGRESS'];
const DLV_RESIDUE_ACTIONS={'force-stop':['Force stop','danger'],clear:['Clear records',''],dismiss:['Dismiss',''],restart:['Restart','']};
function dlvTech(){return state.session?.teamId==='technology-team'}
function dlvCanManage(){return dlvTech()||(state.session?.roles||[]).includes('Application Manager')}
function dlvButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-dlv="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function dlvTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table dlv-table"><thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function dlvUrl(value){return /^https?:\/\/[^\s"'<>]+$/i.test(String(value||''))?String(value):''}
function dlvLink(value,label){const url=dlvUrl(value);return url?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label||url)}</a>`:esc(label||value||'—')}
function dlvNumber(value,digits=1){return value==null||value===''?'—':Number(value).toLocaleString(undefined,{maximumFractionDigits:digits})}
function dlvBand(value){const token=String(value||'');return token?`<span class="dlv-band ${['elite','high','medium','low'].includes(token)?token:''}">${esc(token)}</span>`:'<span class="dlv-band">n/a</span>'}
function dlvSeverity(value){const token=String(value||'info');return `<span class="dlv-severity ${['critical','warning','info'].includes(token)?token:''}">${esc(token)}</span>`}
function dlvBytes(value){const n=Number(value)||0;if(n<1024)return `${n} B`;const units=['KB','MB','GB','TB'];let v=n,i=-1;while(v>=1024&&i<units.length-1){v/=1024;i++}return `${dlvNumber(v,1)} ${units[i]}`}
function dlvSource(s){if(!s)return '';const bits=[s.repository,s.ref,s.commit?String(s.commit).slice(0,12):''].filter(Boolean).map(esc).join(' · ');return `${bits}${s.runUrl?` · ${dlvLink(s.runUrl,'CI run')}`:''}`}

// ------------------------------------------------------------------- render
function renderDelivery(){
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs" role="tablist" aria-label="Delivery">${DLV_TABS.map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===dlv.tab}" class="${id===dlv.tab?'active':''}" data-dlv="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="dlvPanel"><div class="empty">Loading…</div></div>`;
  dlvLoad();
}
async function dlvLoad(){
  const serial=++dlv.serial,tab=dlv.tab;
  try{let stats=null;const html=await DLV_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===dlv.serial&&state.view==='delivery'&&q('#dlvPanel')){if(stats)setStats(stats);q('#dlvPanel').innerHTML=html}}
  catch(error){if(serial===dlv.serial&&q('#dlvPanel'))q('#dlvPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function dlvAfter(message){toast(message);await dlvLoad()}

const DLV_RENDER={
  async releases(){
    const f=dlv.releases;
    const values=await api('/api/releases'+prodQuery({status:f.status,environment:f.environment,limit:300}));dlv.cache.releases=values;
    (this.setStats||setStats)([metric(values.filter(r=>DLV_OPEN.includes(r.status)).length,'OPEN'),metric(values.filter(r=>r.status==='PENDING_APPROVAL').length,'AWAITING APPROVAL'),
      metric(values.filter(r=>r.status==='SUCCEEDED').length,'SUCCEEDED'),metric(values.filter(r=>['FAILED','REJECTED'].includes(r.status)).length,'FAILED / REJECTED')]);
    const environments=[...new Set(values.map(r=>r.environment))].sort();
    const filters=`<form class="dlv-filters" data-dlv-releases aria-label="Filter releases"><label>Status${select('status',[['','All'],['PENDING_APPROVAL','Awaiting approval'],['IN_PROGRESS','In progress'],['SUCCEEDED','Succeeded'],['FAILED','Failed'],['REJECTED','Rejected'],['CANCELLED','Cancelled']],f.status)}</label><label>Environment${select('environment',[['','All'],...environments.map(e=>[e,e])],f.environment)}</label><button type="submit">Filter</button></form>`;
    const rows=values.map(r=>`<tr><td><b>${esc(r.packageId)}</b><small>${esc(r.applicationName||'')}${r.application?` · ${esc(r.application)}`:''}</small></td><td>${esc(r.environment)}<small>${esc(r.mode)}${r.stage?` · stage ${esc(r.stage)}`:''}</small></td><td>${status(r.status)}<small>${esc(r.message||'')}</small></td><td>${esc((r.createdBy||{}).name||'')}<small>${esc(fmt(r.createdAt))}</small></td><td>${dlvSource(r.source)||'—'}</td><td class="prod-row-actions">${dlvButton('Details','release-details',r.id)}${dlvCanManage()&&DLV_OPEN.includes(r.status)&&r.mode!=='create'?dlvButton('Cancel','release-cancel',r.id,'danger'):''}</td></tr>`);
    return panel('Releases','A release deploys one package version to one environment: through the promotion pipeline (approvals and checks) when the environment is a stage, as a staged rollout of the running deployments otherwise, or as a first deployment. CI pipelines create them with POST /api/releases and a service-account key.',
      filters+dlvTable(['Version','Environment','Status','Requested','Source','Actions'],rows,'No releases yet. Create one here or from a CI pipeline.'),
      (dlvCanManage()?dlvButton('New release','release-new','','primary'):'')+dlvButton('Refresh','refresh'));
  },

  async metrics(){
    const m=dlv.metrics;
    const data=await api('/api/delivery/metrics'+prodQuery({days:m.days,environment:m.environment}));dlv.cache.metrics=data;const o=data.overall;
    (this.setStats||setStats)([metric(dlvNumber(o.perWeek,2),'DEPLOYS / WEEK',`${o.deployments} in ${data.days} days`),metric(o.leadTimeHours.median==null?'—':`${dlvNumber(o.leadTimeHours.median)} h`,'LEAD TIME (MEDIAN)'),
      metric(o.changeFailureRatePercent==null?'—':`${dlvNumber(o.changeFailureRatePercent)} %`,'CHANGE FAILURE RATE',`${o.failedChanges} failed`),metric(o.timeToRestoreHours.median==null?'—':`${dlvNumber(o.timeToRestoreHours.median,2)} h`,'TIME TO RESTORE')]);
    const controls=`<form class="dlv-filters" data-dlv-metrics aria-label="Metrics window"><label>Window${select('days',[[7,'Last 7 days'],[30,'Last 30 days'],[90,'Last 90 days'],[180,'Last 180 days']],m.days)}</label><label>Environment${select('environment',[['','All'],...Object.keys(data.environments).map(e=>[e,e])],m.environment)}</label><button type="submit">Show</button></form>`;
    const card=(name,s)=>`<article class="dlv-env"><h3>${esc(name)} ${dlvBand(s.bands.overall)}</h3><dl><dt>Deployments</dt><dd>${esc(s.deployments)} (${esc(dlvNumber(s.perWeek,2))}/week) ${dlvBand(s.bands.deploymentFrequency)}</dd><dt>Lead time (median / p90)</dt><dd>${s.leadTimeHours.median==null?'—':`${esc(dlvNumber(s.leadTimeHours.median))} h / ${esc(dlvNumber(s.leadTimeHours.p90))} h`} ${dlvBand(s.bands.leadTimeHours)}</dd><dt>Change failure rate</dt><dd>${s.changeFailureRatePercent==null?'—':`${esc(dlvNumber(s.changeFailureRatePercent))} %`} ${dlvBand(s.bands.changeFailureRatePercent)}</dd><dt>Time to restore (median)</dt><dd>${s.timeToRestoreHours.median==null?'—':`${esc(dlvNumber(s.timeToRestoreHours.median,2))} h`} ${dlvBand(s.bands.timeToRestoreHours)}</dd></dl></article>`;
    const peak=Math.max(1,...data.weekly.map(w=>w.deployments));
    const chart=data.weekly.length?`<div class="dlv-chart" role="img" aria-label="Deployments per week: ${esc(data.weekly.map(w=>`${w.weekStart} ${w.deployments}`).join(', '))}">${data.weekly.map(w=>`<i title="${esc(`Week of ${w.weekStart}: ${w.deployments} deployments, ${w.failed} failed`)}" style="--value:${Math.max(2,Math.round(w.deployments*100/peak))}%;--failed:${w.deployments?Math.round(w.failed*100/w.deployments):0}%"${w.failed?' class="failed"':''}></i>`).join('')}</div>`:'';
    const rows=data.recent.map(e=>`<tr><td>${esc(fmt(e.time))}</td><td><b>${esc(e.application)}</b><small>${esc(e.environment)}</small></td><td><code>${esc(e.packageId)}</code>${e.first?'<small>first deployment</small>':''}</td><td>${e.failed?`${status('FAILED')}<small>${esc(e.failure||'')}${e.restoredAt?` · restored ${esc(fmt(e.restoredAt))}`:''}</small>`:status('OK')}</td></tr>`);
    const incidents=data.incidents;
    return panel('Delivery performance (DORA)',`${data.method} Incidents: ${incidents.resolved} resolved, ${incidents.open} open${incidents.medianMinutesToResolve==null?'':`, median ${dlvNumber(incidents.medianMinutesToResolve)} min to resolve`}.`,
      controls+`<div class="dlv-envs">${Object.entries(data.environments).map(([name,s])=>card(name,s)).join('')||'<div class="empty">No version changes in this window.</div>'}</div>`+chart+dlvTable(['Time','Application','Version','Outcome'],rows,'No version changes in this window.'));
  },

  async residue(){
    const data=await api('/api/delivery/runtime-residue');dlv.cache.residue=data;
    (this.setStats||setStats)([metric(data.count,'FINDINGS'),metric(data.critical,'CRITICAL','Workers still running after stop/undeploy'),metric(`${data.graceSeconds} s`,'GRACE PERIOD')]);
    const rows=data.findings.map(f=>{const action=DLV_RESIDUE_ACTIONS[f.action];return `<tr><td>${dlvSeverity(f.severity)}<small>${esc(f.kind)}</small></td><td><b>${esc(f.application||f.deploymentId||'—')}</b><small>${esc(f.environment||'')} · ${esc(f.dataPlaneId||'')} · ${esc(f.state||'unknown state')}</small></td><td>${esc(f.detail)}${(f.workers||[]).length?`<small>${esc(f.workers.map(w=>`${w.id}${w.pid?` (pid ${w.pid})`:''}`).join(', '))}</small>`:''}${f.forceStopRequested?'<small>Force stop already requested</small>':''}</td><td class="prod-row-actions">${action&&dlvCanManage()&&f.deploymentId?dlvButton(action[0],`residue-${f.action}`,f.deploymentId,action[1]):''}</td></tr>`});
    return panel('Runtime residue','Workers, threads and records left behind after a stop or undeploy: data planes that keep reporting running workers for a stopped deployment, local worker processes still alive, workers of a previous runtime generation, and stale worker records. A contradiction must persist for the grace period before it is listed.',
      dlvTable(['Severity','Deployment','Finding','Actions'],rows,'Nothing left behind: every stopped or undeployed application has released its workers.'),dlvButton('Refresh','refresh'));
  },

  async retention(){
    const data=await api('/api/delivery/package-retention');dlv.cache.retention=data;const p=data.policy;
    (this.setStats||setStats)([metric(data.candidates.length,'REMOVABLE VERSIONS'),metric(dlvBytes(data.reclaimableBytes),'RECLAIMABLE'),metric(data.kept.length,'KEPT')]);
    const candidates=data.candidates.map(r=>`<tr><td><b>${esc(r.packageId)}</b><small>${esc(r.applicationName||'')}</small></td><td>${esc(dlvTeam(r.teamId))}</td><td>${esc(fmt(r.receivedAt))}<small>${esc(dlvNumber(r.ageDays))} days</small></td><td>${esc(dlvBytes(r.bytes))}</td></tr>`);
    const kept=data.kept.map(r=>`<tr><td><b>${esc(r.packageId)}</b></td><td>${esc(dlvTeam(r.teamId))}</td><td>${esc(r.reason)}</td></tr>`);
    const actions=(dlvTech()?dlvButton('Policy','retention-policy'):'')+(dlvCanManage()&&data.candidates.length?dlvButton('Dry run','retention-dry')+dlvButton('Delete removable versions','retention-apply','','danger'):'');
    return panel('Package retention',`Keeps the newest ${p.keepVersions} version(s) of each application and everything younger than ${p.minAgeDays} days, plus versions in use, rollback targets, versions in recent rollouts, open promotions or releases, and pinned versions${p.protectUndeployed?' and versions of undeployed deployments':''}. Deleting uses the normal package delete, so each removal is audited.`,
      `<h3 class="dlv-help">Removable</h3>${dlvTable(['Version','Team','Uploaded','Size'],candidates,'Nothing to remove under the current policy.')}<h3 class="dlv-help">Kept</h3>${dlvTable(['Version','Team','Why'],kept,'No packages.')}`,actions);
  },

  async integrations(){
    (this.setStats||setStats)([]);
    const origin=String(location?.origin||'https://control-plane.example');
    const release=`curl -sf -X POST "${origin}/api/packages" \\\n  -H "X-Control-Plane-Key: $MINA_CP_TOKEN" -F "file=@dist/orders-1.4.0.mpkg"\n\ncurl -sf -X POST "${origin}/api/releases" \\\n  -H "X-Control-Plane-Key: $MINA_CP_TOKEN" -H "content-type: application/json" \\\n  -d '{"packageId":"orders:1.4.0","environment":"qa","idempotencyKey":"'$GITHUB_RUN_ID'-qa",\n       "source":{"repository":"'$GITHUB_REPOSITORY'","commit":"'$GITHUB_SHA'","runUrl":"..."}}'\n\n# poll until done (each call waits up to 120 s)\ncurl -sf "${origin}/api/releases/<id>?waitSeconds=120" -H "X-Control-Plane-Key: $MINA_CP_TOKEN"`;
    const scrape=`scrape_configs:\n  - job_name: mina-control-plane\n    metrics_path: /api/metrics/prometheus\n    scheme: https\n    static_configs:\n      - targets: ["control-plane.example:8443"]\n    http_headers:\n      X-Control-Plane-Key:\n        secrets: ["<read-only service account token>"]`;
    return panel('CI & monitoring','Use a scoped service account (Security & access → Service accounts) for automation: deploy scope for the environments a pipeline may release to, read scope for monitoring. Keys are shown once; keep them in the CI secret store.',
      `<div class="dlv-help"><h3>Release from a CI pipeline</h3><p>Upload the package, create a release, then poll it. <code class="dlv-code">ci.done</code> and <code class="dlv-code">ci.exitCode</code> tell the job when to stop and whether to fail. A retried step with the same <code class="dlv-code">idempotencyKey</code> returns the existing release. <code class="dlv-code">POST /api/releases/plan</code> is a dry run.</p><pre>${esc(release)}</pre><h3>Prometheus scrape</h3><p>Deployment state and health, data planes, rollouts, promotions, releases, firing alerts, credential expiry and runtime residue in the Prometheus text format.</p><pre>${esc(scrape)}</pre></div>`,
      dlvButton('Download metrics sample','prometheus-sample'));
  },
};
function dlvTeam(id){return (state.teams||[]).find(x=>x.id===id)?.name||id||'—'}

// ------------------------------------------------------------------ dialogs
function dlvReleaseForm(packages){
  const options=packages.map(p=>[`${p.teamId}|${p.packageId}`,`${p.packageId} · ${p.applicationName||''}${dlvTech()?` · ${dlvTeam(p.teamId)}`:''}`]);
  const environments=[...new Set(packages.flatMap(p=>p.environments||(p.environment?[p.environment]:[])))].sort();
  return field('Package version',select('package',options,options[0]?.[0]||''),'Upload new versions on the Applications page or from CI (POST /api/packages).')
    +field('Environment',`<input name="environment" required maxlength="120" list="dlvEnvironments" value="${esc(environments[0]||'')}"><datalist id="dlvEnvironments">${environments.map(e=>`<option value="${esc(e)}">`).join('')}</datalist>`)
    +field('Strategy',select('strategy',[['','Default (canary for several deployments)'],['all-at-once','All at once'],['canary','Canary'],['staged','Staged']],''),'Pipeline stages use their own rollout settings.')
    +field('Bake time (seconds)','<input name="bakeSeconds" type="number" min="0" max="86400" value="60">')
    +field('Comment','<input name="comment" maxlength="2000" placeholder="Why this release">')
    +'<section class="dlv-plan" aria-live="polite"></section>';
}
function dlvPayload(form){const [teamId,packageId]=formValue(form,'package').split('|');const payload={packageId,teamId,environment:formValue(form,'environment'),comment:formValue(form,'comment'),bakeSeconds:formNumber(form,'bakeSeconds')??60};const strategy=formValue(form,'strategy');if(strategy)payload.strategy=strategy;return payload}
function dlvPlanHtml(plan){
  const list=(title,rows)=>rows.length?`<p><b>${esc(title)}</b>: ${esc(rows.map(r=>`${r.application} (${r.packageId||'—'}, ${r.state})`).join('; '))}</p>`:'';
  return `<dl class="dlv-facts"><dt>Mode</dt><dd>${esc(plan.mode)}</dd><dt>Stage</dt><dd>${esc(plan.stage||'—')}</dd><dt>Approvals</dt><dd>${esc(plan.requiredApprovals)}</dd><dt>Freeze</dt><dd>${plan.freeze?esc(`${plan.freeze.name} until ${plan.freeze.until}`):'none'}</dd></dl>${list('Upgrades',plan.targets)}${list('Already on this version',plan.unchanged)}${list('Skipped (not running)',plan.skipped)}${(plan.checks||[]).length?`<ul>${plan.checks.map(c=>`<li>${c.passed?'✔':'✖'} ${esc(c.check)}: ${esc(c.detail)}</li>`).join('')}</ul>`:''}${plan.problems.length?`<p class="notice failure">${esc(plan.problems.join(' '))}</p>`:'<p class="notice success">Ready to release.</p>'}`;
}
function dlvReleaseDetails(r){
  const facts=[['Version',r.packageId],['Environment',r.environment],['Mode',r.mode],['Stage',r.stage||'—'],['Status',r.status],['Message',r.message||'—'],['Requested by',(r.createdBy||{}).name||'—'],['Created',fmt(r.createdAt)],['Completed',r.completedAt?fmt(r.completedAt):'—'],['Idempotency key',r.idempotencyKey||'—'],['Promotion',r.promotionId||'—'],['Rollout',r.rolloutId?`${r.rolloutId}${r.rollout?` (${r.rollout.status}, wave ${Number(r.rollout.currentWave||0)+1}/${r.rollout.waves})`:''}`:'—'],['Approvals',r.approvals?`${r.approvals.received}/${r.approvals.required}`:'—'],['Deployments',(r.deploymentIds||[]).map(prodDeploymentName).join(', ')||'—'],['Comment',r.comment||'—']];
  const source=r.source||{};
  return `<dl class="dlv-facts">${facts.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}<dt>Source</dt><dd>${dlvSource(source)||'—'}${source.committedAt?`<small> committed ${esc(fmt(source.committedAt))}</small>`:''}</dd></dl><h3>Events</h3><ul class="dlv-events">${(r.events||[]).slice().reverse().map(e=>`<li class="${['error','warning'].includes(e.level)?e.level:''}"><small>${esc(fmt(e.time))}</small>${esc(e.message)}</li>`).join('')||'<li>No events.</li>'}</ul>`;
}

const DLV_ACTIONS={
  async tab(id){dlv.tab=id;renderDelivery()},
  async refresh(){await dlvLoad()},
  async 'release-new'(){
    const packages=await api('/api/packages');if(!packages.length){toast('Upload a package first',true);return}
    const result=await prodDialog('New release',dlvReleaseForm(packages),{submit:'Release',wide:true,onSubmit:async form=>{
      const payload=dlvPayload(form);const plan=await prodJson('/api/releases/plan',payload);const target=form.querySelector('.dlv-plan');
      if(target)target.innerHTML=dlvPlanHtml(plan);
      if(plan.problems.length)throw Error('The release cannot start; see the checks above.');
      const planned=JSON.stringify(payload);if(form.dataset.planned!==planned){form.dataset.planned=planned;throw Error('Review the plan above, then select Release again.')}
      return prodJson('/api/releases',payload)}});
    if(result)await dlvAfter(`Release ${result.status.toLowerCase().replace('_',' ')}`);
  },
  async 'release-details'(id){const r=await api(`/api/releases/${encodeURIComponent(id)}`);await prodDialog(`Release ${r.packageId} → ${r.environment}`,dlvReleaseDetails(r),{wide:true})},
  async 'release-cancel'(id){
    const body=`<p>Cancel this release? A pending promotion is withdrawn; a running rollout is aborted.</p>${checkbox('rollback','Roll back deployments that were already upgraded',true)}${field('Reason','<input name="comment" maxlength="1000">')}`;
    const result=await prodDialog('Cancel release',body,{submit:'Cancel release',onSubmit:form=>prodJson(`/api/releases/${encodeURIComponent(id)}/cancel`,{comment:formValue(form,'comment'),rollback:formChecked(form,'rollback')})});
    if(result)await dlvAfter('Cancel requested');
  },
  async 'residue-force-stop'(id){if(!confirm('Force stop the workers left behind by this deployment? They are killed without draining in-flight work.'))return;const r=await prodJson(`/api/delivery/runtime-residue/${encodeURIComponent(id)}/force-stop`,{});await dlvAfter(r.detail)},
  async 'residue-clear'(id){const r=await prodJson(`/api/delivery/runtime-residue/${encodeURIComponent(id)}/clear`,{});await dlvAfter(`${r.cleared} record(s) cleared`)},
  async 'residue-dismiss'(id){await prodJson(`/api/delivery/runtime-residue/${encodeURIComponent(id)}/dismiss`,{});await dlvAfter('Dismissed')},
  async 'residue-restart'(id){if(!confirm('Restart this deployment to replace the previous-generation workers?'))return;await prodJson(`/api/delivery/runtime-residue/${encodeURIComponent(id)}/restart`,{});await dlvAfter('Restart requested')},
  async 'retention-policy'(){
    const p=dlv.cache.retention?.policy||{};
    const body=field('Keep newest versions','<input name="keepVersions" type="number" min="1" max="1000" required value="'+esc(p.keepVersions??5)+'">','Per team and application.')
      +field('Minimum age (days)','<input name="minAgeDays" type="number" min="0" max="3650" required value="'+esc(p.minAgeDays??14)+'">')
      +checkbox('protectUndeployed','Keep versions referenced by undeployed deployments (their backups stay restorable)',p.protectUndeployed!==false)
      +field('Pinned versions',`<textarea name="pinned" rows="4" placeholder="technology-team/orders:1.2.3">${esc((p.pinned||[]).join('\n'))}</textarea>`,'One per line: <teamId>/<artifact>:<version>.');
    const result=await prodDialog('Retention policy',body,{submit:'Save',wide:true,onSubmit:form=>prodJson('/api/delivery/package-retention',{keepVersions:formNumber(form,'keepVersions'),minAgeDays:formNumber(form,'minAgeDays'),protectUndeployed:formChecked(form,'protectUndeployed'),pinned:formValue(form,'pinned').split(/\r?\n/).map(x=>x.trim()).filter(Boolean)},'PUT')});
    if(result)await dlvAfter('Retention policy saved');
  },
  async 'retention-dry'(){const r=await prodJson('/api/delivery/package-retention/apply',{dryRun:true});await prodDialog('Retention dry run',`<p>${esc(r.wouldDelete.length)} version(s), ${esc(dlvBytes(r.reclaimableBytes))} would be deleted:</p><ul>${r.wouldDelete.map(x=>`<li><code>${esc(x.packageId)}</code> · ${esc(dlvTeam(x.teamId))}</li>`).join('')}</ul>`,{wide:true})},
  async 'retention-apply'(){
    const count=(dlv.cache.retention?.candidates||[]).length;
    if(!confirm(`Permanently delete ${count} package version(s)? This cannot be undone.`))return;
    const r=await prodJson('/api/delivery/package-retention/apply',{dryRun:false});
    await dlvAfter(`${r.deleted.length} version(s) deleted${r.errors.length?`, ${r.errors.length} kept`:''}`);
  },
  async 'prometheus-sample'(){await prodDownload('/api/metrics/prometheus','mina-metrics.txt');toast('Metrics sample downloaded')},
};

document.addEventListener('click',event=>{
  const button=event.target.closest?.('[data-dlv]');if(!button||button.disabled)return;
  const handler=DLV_ACTIONS[button.dataset.dlv];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-dlv-releases]')){event.preventDefault();dlv.releases={status:formValue(form,'status'),environment:formValue(form,'environment')};dlvLoad()}
  else if(form?.matches?.('[data-dlv-metrics]')){event.preventDefault();dlv.metrics={days:Number(formValue(form,'days'))||30,environment:formValue(form,'environment')};dlvLoad()}
});

pageMeta.delivery=['RUN & DELIVER','Delivery','CI/CD releases, delivery performance, runtime residue after stop or undeploy, and package retention.'];
const previousDeliveryRender=render;
render=function(){return state.view==='delivery'?renderDelivery():previousDeliveryRender()};
