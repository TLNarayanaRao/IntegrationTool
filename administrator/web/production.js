// Production runtime console: staged rollouts, promotions, alert rules and
// notification channels, maintenance windows, SLOs, transaction tracking,
// expiry tracking, drift, the hash-chained audit ledger and state backups.
// Every value from the API is rendered through esc(); actions use data
// attributes and one delegated click handler (no inline script).
const prod={tab:'overview',serial:0,cache:{},timer:null};
const PROD_TABS=[
  ['overview','Overview',false],['rollouts','Rollouts',false],['promotions','Promotions',false],['alerts','Alerts',true],
  ['channels','Notification channels',true],['maintenance','Maintenance',false],['slos','SLOs',false],['tracking','Tracking',false],
  ['expiry','Certificates & secrets',true],['drift','Drift',false],['ledger','Audit ledger',true],['backups','Backups',true]];
// Notification event kinds a channel can subscribe to (notifications.EVENT_KINDS); the
// last seven are opt-in lifecycle events, so they are not pre-selected for new channels.
const PROD_EVENT_KINDS=[['alert','Alerts'],['rollout','Rollouts'],['promotion','Promotions'],['change','Change requests'],['release','Releases'],['report','Scheduled reports'],['backup','Backups'],['test','Tests'],
  ['deployment','Deployment lifecycle (deploy, start, stop, undeploy, failures)'],['drift','New drift findings'],['approval','Waiting for approval'],['expiry','Certificates and secrets expiring'],['agent','Agents offline / back online'],['recovery','Automatic restarts of failed applications'],['anomaly','Unusual application behaviour']];
const PROD_DEFAULT_EVENTS=['alert','rollout','promotion','change','release','report','backup','test'];
function prodTech(){return state.session?.teamId==='technology-team'}
function prodCanManage(){return prodTech()||(state.session?.roles||[]).includes('Application Manager')}
function prodTabs(){return PROD_TABS.filter(([, ,tech])=>!tech||prodTech())}
function prodJson(url,body,method='POST'){return api(url,{method,headers:{'content-type':'application/json'},body:JSON.stringify(body??{})})}
function prodQuery(values){const params=new URLSearchParams();for(const [key,value] of Object.entries(values))if(value!==''&&value!=null)params.set(key,value);const text=params.toString();return text?`?${text}`:''}
function prodButton(label,action,id='',extra='',kind=''){return `<button type="button" class="${kind}" data-prod="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function prodTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table"><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function prodNumber(value,digits=1){return value==null||value===''?'—':Number(value).toLocaleString(undefined,{maximumFractionDigits:digits})}
function prodDeploymentName(id){const item=(state.deployments||[]).find(x=>x.id===id);return item?`${item.application} · ${item.environment}`:id}
function prodIso(local){if(!local)return '';const value=new Date(local);return Number.isNaN(value.getTime())?'':value.toISOString()}
function prodLocal(date){const pad=n=>String(n).padStart(2,'0');return `${date.getFullYear()}-${pad(date.getMonth()+1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`}

// ------------------------------------------------------------------ dialogs
// Native <dialog> sized by admin.css (fits the viewport); the body scrolls and
// the action row stays visible at the bottom for short windows and large fonts.
function prodDialog(title,bodyHtml,{submit='Save',onSubmit=null,wide=false}={}){
  return new Promise(resolve=>{
    const dialog=document.createElement('dialog');dialog.className=`prod-dialog${wide?' wide':''}`;
    dialog.innerHTML=`<form method="dialog" class="prod-form"><div class="modal-title"><h2>${esc(title)}</h2><button type="button" class="icon" data-close aria-label="Close">×</button></div><div class="prod-body">${bodyHtml}</div><p class="prod-error" role="alert" hidden></p><div class="modal-actions prod-actions"><button type="button" data-close>${onSubmit?'Cancel':'Close'}</button>${onSubmit?`<button class="primary" type="submit">${esc(submit)}</button>`:''}</div></form>`;
    document.body.append(dialog);
    const form=dialog.querySelector('form'),error=dialog.querySelector('.prod-error');let result=null;
    dialog.querySelectorAll('[data-close]').forEach(button=>button.addEventListener('click',()=>dialog.close()));
    form.addEventListener('submit',async event=>{event.preventDefault();if(!onSubmit){dialog.close();return}
      const button=form.querySelector('[type=submit]');button.disabled=true;error.hidden=true;
      try{result=await onSubmit(form);dialog.close()}catch(failure){error.textContent=failure.message;error.hidden=false}finally{button.disabled=false}});
    dialog.addEventListener('close',()=>{dialog.remove();resolve(result)},{once:true});
    dialog.showModal();dialog.querySelector('input,select,textarea')?.focus();
  });
}
function field(label,control,help=''){return `<label class="prod-field">${esc(label)}${control}${help?`<small>${esc(help)}</small>`:''}</label>`}
function input(name,value='',type='text',extra=''){return `<input name="${esc(name)}" type="${esc(type)}" value="${esc(value)}" ${extra}>`}
function select(name,options,value='',extra=''){return `<select name="${esc(name)}" ${extra}>${options.map(([v,l])=>`<option value="${esc(v)}" ${String(v)===String(value)?'selected':''}>${esc(l)}</option>`).join('')}</select>`}
function checkbox(name,label,checked=false){return `<label class="desk-check prod-check"><input type="checkbox" name="${esc(name)}" ${checked?'checked':''}> ${esc(label)}</label>`}
function checklist(name,options,selected=[]){return options.length?`<div class="prod-checklist">${options.map(([v,l])=>`<label class="desk-check prod-check"><input type="checkbox" name="${esc(name)}" value="${esc(v)}" ${selected.includes(v)?'checked':''}> ${esc(l)}</label>`).join('')}</div>`:'<div class="empty">Nothing to choose from.</div>'}
function formValue(form,name){return form.elements[name]?.value?.trim()??''}
function formNumber(form,name){const value=formValue(form,name);return value===''?null:Number(value)}
function formChecked(form,name){return Boolean(form.elements[name]?.checked)}
function formList(form,name){return [...form.querySelectorAll(`input[name="${CSS.escape(name)}"]:checked`)].map(x=>x.value)}

function prodSloForm(s={},deployment=''){return `<div class="form-grid">${field('Name',input('name',s.name||'','text','required maxlength="160"'))}${deployment}${field('Task (optional)',input('taskId',s.taskId||'','text','maxlength="250" placeholder="All flows"'))}${field('Objective %',input('objectivePercent',s.objectivePercent??'99.5','number','min="50" max="99.999" step="0.001" required'))}${field('Latency threshold (ms)',input('latencyThresholdMs',s.latencyThresholdMs??'','number','min="0.001" step="any" placeholder="Success only"'))}${field('Window (days)',input('windowDays',s.windowDays??30,'number','min="1" max="90"'))}</div>`}
function prodSloPayload(form){return {name:formValue(form,'name'),taskId:formValue(form,'taskId')||null,objectivePercent:formNumber(form,'objectivePercent'),latencyThresholdMs:formNumber(form,'latencyThresholdMs'),windowDays:formNumber(form,'windowDays')||30}}
function prodExpiryManaged(item){return ['team-token','service-account'].includes(item?.source)||/^(token|service-account):/.test(String(item?.id||''))}
function prodExpiryForm(item={}){
  const kinds=[['certificate','Certificate'],['secret','Secret'],['api-key','API key'],['password','Password'],['license','License'],['other','Other']];
  return `<div class="form-grid">${field('Name',input('name',item.name||'','text','required maxlength="160"'))}${field('Kind',select('kind',kinds,item.kind||'certificate'))}${field(item.id?'New expiry date':'Expires',input('expiresAt','','datetime-local'),'Or paste a certificate below')}${field('Warn days before',input('warningDays',item.warningDays||30,'number','min="1" max="365"'))}${field('Owner',input('owner',item.owner||'','text','maxlength="160"'))}</div>${field('PEM certificate (optional, not stored)',`<textarea name="certificatePem" rows="6" class="prod-code" spellcheck="false" placeholder="-----BEGIN CERTIFICATE-----"></textarea>`)}${field('Notes',`<textarea name="notes" rows="2" maxlength="1000">${esc(item.notes||'')}</textarea>`)}`;
}
function prodExpiryPayload(form){return {name:formValue(form,'name'),kind:formValue(form,'kind'),expiresAt:prodIso(formValue(form,'expiresAt'))||null,certificatePem:formValue(form,'certificatePem')||null,warningDays:formNumber(form,'warningDays')||30,owner:formValue(form,'owner'),notes:formValue(form,'notes')}}

// True while a filter above a list holds a choice that was not applied yet: a refresh would throw it away.
function prodFilterEdited(){
  return [...document.querySelectorAll('#content form.prod-filter')].some(form=>[...form.elements].some(x=>{
    if(x===document.activeElement&&x.tagName!=='BUTTON')return true;
    if(x.tagName==='SELECT'){const chosen=[...x.options].findIndex(o=>o.defaultSelected);return x.selectedIndex!==(chosen<0?0:chosen)}
    if(x.type==='checkbox'||x.type==='radio')return x.checked!==x.defaultChecked;
    return ['INPUT','TEXTAREA'].includes(x.tagName)&&x.value!==x.defaultValue}));
}
async function prodDownload(url,fallbackName){
  const headers={};if(controlPlaneKey)headers['X-Admin-Key']=controlPlaneKey;if(state.activeTeam)headers['X-Mina-Team']=state.activeTeam;
  const response=await request(url,{headers});if(!response.ok)throw Error(await responseErrorText(response,httpErrorText(response)))
  const disposition=response.headers.get('content-disposition')||'';const match=/filename="?([^";]+)"?/.exec(disposition);
  const name=match?.[1]||fallbackName;
  const link=document.createElement('a');link.href=URL.createObjectURL(await spreadsheetBlob(await response.blob(),name));link.download=name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

// ------------------------------------------------------------------- render
function renderProduction(){
  if(!prodTabs().some(([id])=>id===prod.tab))prod.tab='overview';
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs" role="tablist" aria-label="Rollouts and alerting">${prodTabs().map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===prod.tab}" class="${id===prod.tab?'active':''}" data-prod="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="prodPanel"><div class="empty">Loading…</div></div>`;
  prodLoad();
}
async function prodLoad(){
  const serial=++prod.serial,tab=prod.tab;
  try{let stats=null;const html=await PROD_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===prod.serial&&state.view==='production'&&q('#prodPanel')){if(stats)setStats(stats);q('#prodPanel').innerHTML=html}}
  catch(error){if(serial===prod.serial&&q('#prodPanel'))q('#prodPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}

const PROD_RENDER={
  async overview(){
    const o=await api('/api/production/overview');prod.cache.overview=o;
    (this.setStats||setStats)([metric(o.rollouts.active,'ACTIVE ROLLOUTS',`${o.rollouts.waitingApproval} waiting for approval`),metric(o.promotions.pendingApproval,'PROMOTIONS TO APPROVE',`${o.promotions.executing} executing`),
      metric(o.alerts?o.alerts.firing:'—','FIRING ALERTS',o.alerts?`${o.alerts.unacknowledged} unacknowledged`:''),metric(o.drift,'DEPLOYMENTS WITH DRIFT',o.maintenance.freezeActive?'Change freeze active':`${o.maintenance.active} maintenance window(s)`)]);
    const tiles=[['rollouts','Staged rollouts','Canary and wave rollouts with health gates and automatic rollback.'],['promotions','Promotion pipeline','Promote versions dev → test → production with approvals and checks.'],
      ['alerts','Alert rules','Error rate, latency, no traffic, offline agents, failed deployments and expiring certificates.'],['slos','Service levels','Success rate, latency percentiles, availability and error budgets.'],
      ['tracking','Transaction tracking','Find a job by correlation id across machines and see its activity timeline.'],['maintenance','Maintenance windows','Silence alerts and freeze changes during planned work.'],
      ['drift','Configuration drift','Compare desired state with what the runtime reports, then reconcile.'],['ledger','Audit ledger','Tamper-evident, hash-chained record of every operator action.'],
      ['backups','State backups','Back up and restore the Control Plane state for disaster recovery.']].filter(([id])=>prodTabs().some(([tab])=>tab===id));
    return `${o.maintenance.freezeActive?'<p class="notice failure">A change freeze is active. Deployment changes are refused unless a Technology Team operator overrides the freeze.</p>':''}${o.notificationsWaiting?`<p class="notice failure">${esc(o.notificationsWaiting)} notification(s) wait because a channel is not reachable. ${prodButton('Show channels','tab','channels')}</p>`:''}<div class="prod-tiles">${tiles.map(([id,title,text])=>`<button type="button" class="prod-tile" data-prod="tab" data-id="${esc(id)}"><b>${esc(title)}</b><small>${esc(text)}</small></button>`).join('')}</div>`;
  },

  async rollouts(){
    const values=await api('/api/production/rollouts');prod.cache.rollouts=values;
    const rows=values.map(r=>{const wave=Math.min(r.currentWave+1,r.waves.length);return `<tr><td><b>${esc(r.name)}</b><small>${esc(r.applicationName||'')} → ${esc(r.targetPackageId)}</small></td><td>${status(r.status)}</td><td>${esc(wave)}/${esc(r.waves.length)}</td><td>${esc(Object.keys(r.deployments||{}).length)}</td><td>${esc(r.createdBy?.name||'')}<small>${fmt(r.createdAt)}</small></td><td class="prod-row-actions">${prodButton('Details','rollout-view',r.id)}${prodCanManage()&&r.status==='WAITING_APPROVAL'?prodButton('Promote','rollout-promote',r.id,'','primary'):''}${prodCanManage()&&['PENDING','RUNNING','WAITING_APPROVAL'].includes(r.status)?prodButton('Abort','rollout-abort',r.id,'','danger'):''}${prodCanManage()&&['RUNNING','WAITING_APPROVAL','SUCCEEDED','FAILED','ABORTED'].includes(r.status)?prodButton('Roll back','rollout-rollback',r.id,'','danger'):''}</td></tr>`});
    return panel('Staged rollouts','Waves are upgraded one at a time and must pass their health gates before the next wave starts',prodTable(['Rollout','Status','Wave','Deployments','Started by','Actions'],rows,'No rollouts yet. Start one to upgrade running deployments wave by wave.'),prodCanManage()?prodButton('New rollout','rollout-new','','','primary'):'');
  },

  async promotions(){
    const [pipeline,values]=await Promise.all([api('/api/production/promotion-pipeline'),api('/api/production/promotions')]);prod.cache.pipeline=pipeline;prod.cache.promotions=values;
    const stages=pipeline.stages.map((s,i)=>`<span class="prod-stage"><b>${esc(s.name)}</b><small>${esc(s.environment)} · ${esc(s.requiredApprovals)} approval(s)</small></span>${i<pipeline.stages.length-1?'<i class="prod-arrow">→</i>':''}`).join('');
    const rows=values.map(p=>{const approvals=p.approvals.filter(a=>a.decision==='approve').length;return `<tr><td><b>${esc(p.packageId)}</b><small>${esc(p.fromStage||'—')} → ${esc(p.toStage)}</small></td><td>${status(p.status)}</td><td>${esc(approvals)}/${esc(p.requiredApprovals)}</td><td>${p.checks.every(c=>c.passed)?'<span class="prod-ok">All passed</span>':`<span class="prod-bad">${esc(p.checks.filter(c=>!c.passed).length)} failing</span>`}</td><td>${esc(p.requestedBy?.name||'')}<small>${fmt(p.requestedAt)}</small></td><td class="prod-row-actions">${prodButton('Details','promotion-view',p.id)}${p.status==='PENDING_APPROVAL'?prodButton('Approve','promotion-approve',p.id,'','primary')+prodButton('Reject','promotion-reject',p.id,'','danger'):''}${prodCanManage()&&p.status==='APPROVED'?prodButton('Execute','promotion-execute',p.id,'','primary'):''}${prodCanManage()&&['PENDING_APPROVAL','APPROVED'].includes(p.status)?prodButton('Cancel','promotion-cancel',p.id):''}</td></tr>`});
    return panel('Pipeline','Each stage maps to a package environment; promotions upgrade that stage\'s running deployments',`<div class="prod-pipeline">${stages}</div>`,prodTech()?prodButton('Edit pipeline','pipeline-edit'):'')
      +panel('Promotions','Requests, approvals (four-eyes), required checks and immutable history',prodTable(['Version','Status','Approvals','Checks','Requested by','Actions'],rows,'No promotions requested yet.'),prodCanManage()?prodButton('Request promotion','promotion-new','','','primary'):'');
  },

  async alerts(){
    const [rules,incidents,metrics,channels]=await Promise.all([api('/api/production/alert-rules'),api('/api/production/alert-incidents'),api('/api/production/alert-metrics'),api('/api/production/notification-channels')]);
    Object.assign(prod.cache,{rules,incidents,metrics,channels});
    const sorted=[...incidents].sort((a,b)=>(a.status==='FIRING'?0:1)-(b.status==='FIRING'?0:1));
    const incidentRows=sorted.slice(0,100).map(i=>`<tr><td><b>${esc(i.ruleName)}</b><small>${esc(i.targetName)}</small></td><td>${status(i.status)}${i.silenced?' <em class="prod-tag">silenced</em>':''}${i.acknowledgedAt?` <em class="prod-tag">ack ${esc(i.acknowledgedBy)}</em>`:''}</td><td>${esc(i.severity)}</td><td>${esc(prodNumber(i.lastValue,2))} <small>${esc(i.operator)} ${esc(i.threshold)}</small></td><td>${fmt(i.startedAt)}${i.resolvedAt?`<small>resolved ${fmt(i.resolvedAt)}</small>`:''}</td><td class="prod-row-actions">${i.status==='FIRING'&&!i.acknowledgedAt?prodButton('Acknowledge','incident-ack',i.id):''}</td></tr>`);
    const ruleRows=rules.map(r=>`<tr><td><b>${esc(r.name)}</b><small>${esc(r.metric)} ${esc(r.operator)} ${esc(r.threshold)}${r.forSeconds?` for ${esc(r.forSeconds)} s`:''}</small></td><td>${esc(r.severity)}</td><td>${esc(r.deploymentId?prodDeploymentName(r.deploymentId):r.dataPlaneId||r.environment||'All targets')}</td><td>${(r.channelIds||[]).length?`${esc(r.channelIds.length)} channel(s)`:'Nobody. Edit the rule to choose a channel'}${r.escalateAfterSeconds?`<small>escalates after ${esc(r.escalateAfterSeconds)} s</small>`:''}</td><td>${r.enabled===false?status('OFF'):`${esc(r.firing)} firing · ${esc(r.pending)} pending`}</td><td class="prod-row-actions">${prodButton('Edit','rule-edit',r.id)}${prodButton(r.enabled===false?'Switch on':'Switch off','rule-switch',r.id)}${prodButton('Delete','rule-delete',r.id,'','danger')}</td></tr>`);
    return panel('Incidents','Firing incidents first; notifications are sent once per transition',prodTable(['Rule','Status','Severity','Value','Started','Actions'],incidentRows,'No incidents.'),prodButton('Evaluate now','rules-evaluate'))
      +panel('Alert rules',`${metrics.length} metrics: ${metrics.map(m=>m.metric).join(', ')}`,prodTable(['Rule','Severity','Scope','Notify','State','Actions'],ruleRows,'No alert rules. Add one to watch error rate, latency, traffic, agents or expiring certificates.'),prodButton('New rule','rule-new','','','primary'));
  },

  async channels(){
    const [channels,deliveries]=await Promise.all([api('/api/production/notification-channels'),api('/api/production/notification-deliveries?limit=50')]);prod.cache.channels=channels;
    const rows=channels.map(c=>`<tr><td><b>${esc(c.name)}</b><small>${esc(c.target)}</small></td><td>${esc(c.type)}${c.config?.signed?' <em class="prod-tag">signed</em>':''}</td><td>${esc((c.events||[]).join(', '))}<small>min ${esc(c.minSeverity)}</small></td><td>${c.enabled?status(c.delivery?.waiting?'NOT REACHABLE':'ENABLED'):status('DISABLED')}${c.delivery?.waiting?`<small>${esc(c.delivery.waiting)} waiting since ${fmt(c.delivery.waitingSince)}${c.delivery.nextAttemptAt?` · next try ${fmt(c.delivery.nextAttemptAt)}`:''}</small>`:c.delivery?.lastDeliveredAt?`<small>last sent ${fmt(c.delivery.lastDeliveredAt)}</small>`:''}</td><td class="prod-row-actions">${c.delivery?.waiting?prodButton('Try now','channel-retry',c.id,'','primary'):''}${prodButton('Send test','channel-test',c.id)}${prodButton('Edit','channel-edit',c.id)}${prodButton('Events','channel-events',c.id)}${prodButton('Delete','channel-delete',c.id,'','danger')}</td></tr>`);
    const deliveryRows=deliveries.map(d=>`<tr><td>${esc(d.channelName)}<small>${esc(d.channelType)}</small></td><td>${esc(d.title)}<small>${esc(d.eventKind)} · ${esc(d.severity)}</small></td><td>${status(d.status)}</td><td>${esc(d.attempts)}</td><td>${esc(d.error||(d.summary?'Sent in a summary':d.responseCode)||'')}</td><td>${fmt(d.queuedAt)}</td><td class="prod-row-actions">${d.canResend?prodButton('Send again','delivery-resend',d.id):''}</td></tr>`);
    const lost=channels.filter(c=>c.delivery?.waiting);
    const banner=lost.length?`<p class="notice failure">${lost.map(c=>`${esc(c.name)} is not reachable (${esc(c.delivery.error||'no answer')}).`).join(' ')} Nothing is lost: the messages wait here and are sent when the channel answers again, for up to 3 days.</p>`:'';
    return banner+panel('Notification channels','Webhook URLs, signing secrets and SMTP passwords are encrypted and never shown again',prodTable(['Channel','Type','Events','State','Actions'],rows,'No channels. Add a webhook, Slack, Teams, PagerDuty, Opsgenie or email channel.'),prodButton('New channel','channel-new','','','primary'))
      +panel('Recent deliveries','The latest 50. A message whose channel does not answer waits and is sent later',prodTable(['Channel','Notification','Status','Attempts','Result','Queued',''],deliveryRows,'No deliveries yet.'),prodButton('Refresh','refresh'));
  },

  async maintenance(){
    const values=await api('/api/production/maintenance-windows?includeExpired=true');prod.cache.windows=values;
    const rows=values.slice().reverse().map(w=>`<tr><td><b>${esc(w.name)}</b><small>${esc(w.comment||'')}</small></td><td>${status(w.status)}</td><td>${fmt(w.startsAt)}<small>until ${fmt(w.endsAt)}</small></td><td>${w.suppressAlerts?'<em class="prod-tag">silence alerts</em>':''}${w.freezeChanges?'<em class="prod-tag danger">change freeze</em>':''}</td><td>${esc([...(w.dataPlaneIds||[]),...(w.deploymentIds||[]).map(prodDeploymentName)].join(', ')||'Everything')}</td><td class="prod-row-actions">${prodTech()&&['ACTIVE','SCHEDULED'].includes(w.status)?prodButton('Change','window-edit',w.id)+prodButton('Cancel','window-cancel',w.id,'','danger'):''}</td></tr>`);
    return panel('Maintenance windows','Silence alert notifications and freeze changes during planned work; stop and kill stay allowed',prodTable(['Window','Status','When','Effect','Scope','Actions'],rows,'No maintenance windows.'),prodTech()?prodButton('Schedule window','window-new','','','primary'):'');
  },

  async slos(){
    const values=await api('/api/production/slos');prod.cache.slos=values;
    const cards=values.map(s=>{const budget=s.errorBudget;const remaining=budget?Math.max(0,Math.min(100,budget.remainingPercent)):null;
      return `<article class="card prod-slo"><div class="card-head"><div><small>${esc(s.application||s.deploymentId)} · ${esc(s.environment||'')}${s.taskId?` · ${esc(s.taskId)}`:''}</small><b>${esc(s.name)}</b><small>Objective ${esc(s.objectivePercent)}%${s.latencyThresholdMs?` within ${esc(s.latencyThresholdMs)} ms`:''}</small></div>${status(s.status)}</div>
      ${budget?`<div class="prod-budget" title="Error budget remaining"><i style="--value:${remaining}%"></i><span>${esc(prodNumber(budget.remainingPercent,1))}% error budget left (${esc(budget.window)})</span></div>`:`<p class="notice">${s.metricsEnabled?'No jobs recorded in the window yet.':'Enable Activity timing on this deployment to measure jobs.'}</p>`}
      ${prodTable(['Window','Jobs','Success','p50','p95','p99','Burn','Availability'],s.windows.map(w=>`<tr><td>${esc(w.window)}</td><td>${esc(w.jobs)}</td><td>${esc(prodNumber(w.successPercent,3))}%</td><td>${esc(prodNumber(w.p50Ms))}</td><td>${esc(prodNumber(w.p95Ms))}</td><td>${esc(prodNumber(w.p99Ms))}</td><td>${esc(prodNumber(w.burnRate,2))}</td><td>${w.availabilityPercent==null?'—':`${esc(prodNumber(w.availabilityPercent,2))}%`}</td></tr>`),'')}
      <div class="actions">${prodCanManage()?prodButton('Edit','slo-edit',s.id)+prodButton('Delete','slo-delete',s.id,'','danger'):''}</div></article>`});
    return panel('Service level objectives','Jobs are grouped by correlation id from Activity timing; latency in milliseconds',`<div class="cards prod-slo-grid">${cards.join('')||'<div class="empty">No SLOs defined.</div>'}</div>`,prodCanManage()?prodButton('New SLO','slo-new','','','primary'):'');
  },

  async tracking(){
    const f=prod.cache.trackingFilter||{};const deployments=(state.deployments||[]).filter(x=>x.state!=='UNDEPLOYED');
    let results='';
    if(prod.cache.trackingSearched){const data=await api('/api/production/tracking/search'+prodQuery(f));
      results=`<p class="prod-muted">${esc(data.count)} job(s) · ${esc(data.trackedDeployments)} of ${esc(data.visibleDeployments)} deployments collect Activity timing</p>`+prodTable(['Correlation id','Status','Application','Task','Activities','Activity time (ms)','Last activity',''],data.results.map(r=>`<tr><td><code>${esc(r.correlationId)}</code></td><td>${status(r.status)}</td><td>${esc(r.application)}<small>${esc(r.environment)} · ${esc(r.dataPlaneId)}</small></td><td>${esc(r.taskId)}</td><td>${esc(r.activityCount)}</td><td>${esc(prodNumber(r.activityTimeMs))}</td><td>${fmt(r.lastActivityAt)}</td><td class="prod-row-actions"><button type="button" data-prod="tracking-view" data-id="${esc(r.deploymentId)}" data-correlation="${esc(r.correlationId)}">Timeline</button></td></tr>`),'No matching jobs.')}
    return panel('Find a transaction','Search executed jobs by correlation id (prefix) across every machine you can see',`<form class="prod-search" data-prod-form="tracking">${field('Correlation id',input('correlationId',f.correlationId||'','search','placeholder="order-1042" maxlength="250"'))}${field('Deployment',select('deploymentId',[['','All deployments'],...deployments.map(x=>[x.id,`${x.application} · ${x.environment}`])],f.deploymentId||''))}${field('Status',select('status',[['','Any'],['failed','Failed'],['succeeded','Succeeded']],f.status||''))}${field('Since',input('since',f.sinceLocal||'','datetime-local'))}<button class="primary" type="submit">Search</button></form>${results}`);
  },

  async expiry(){
    const values=await api('/api/production/expiry');
    prod.cache.expiry=values;
    const rows=values.map(i=>`<tr><td><b>${esc(i.name)}</b><small>${esc(i.subject||i.owner||'')}</small></td><td>${esc(i.kind)}<small>${esc(i.source||'')}</small></td><td>${fmt(i.expiresAt)}${i.renewedAt?`<small>renewed ${fmt(i.renewedAt)}</small>`:''}</td><td>${esc(prodNumber(i.daysRemaining,1))}</td><td>${status(i.status)}</td><td class="prod-row-actions">${prodExpiryManaged(i)?'<small>Renew where it is issued</small>':prodButton('Edit / renew','expiry-edit',i.id)+prodButton('Stop tracking','expiry-delete',i.id,'','danger')}</td></tr>`);
    return panel('Certificates, secrets and credentials','Delivery-team access tokens and service accounts are tracked automatically; add a certificate-expiry alert rule, or subscribe a channel to expiry events, to be notified',prodTable(['Item','Kind','Expires','Days left','Status','Actions'],rows,'Nothing tracked yet.'),prodButton('Track item','expiry-new','','','primary'));
  },

  async drift(){
    const data=await api('/api/production/drift');
    const rows=data.deployments.map(d=>`<tr><td><b>${esc(d.application)}</b><small>${esc(d.environment)} · ${esc(d.dataPlaneId)} · ${esc(d.packageId)}</small></td><td>${status(d.state)}</td><td>${d.findings.map(f=>`<div><em class="prod-tag">${esc(f.kind)}</em> ${esc(f.detail)}</div>`).join('')}</td><td class="prod-row-actions">${prodCanManage()&&d.findings.some(f=>f.reconcile)?prodButton('Reconcile','drift-reconcile',d.deploymentId,'','primary'):''}</td></tr>`);
    return panel('Configuration drift',`Checked ${fmt(data.checkedAt)}`,prodTable(['Deployment','State','Findings','Actions'],rows,'No drift: every deployment matches its desired state.'),prodButton('Check again','refresh'));
  },

  async ledger(){
    const f=prod.cache.ledgerFilter||{};const data=await api('/api/production/audit-ledger'+prodQuery({...f,limit:200}));const verify=prod.cache.ledgerVerify;
    const rows=data.entries.map(e=>`<tr><td>${esc(e.seq)}</td><td>${fmt(e.time)}</td><td>${esc(e.event?.actor)}<small>${esc(e.event?.teamId)}</small></td><td><b>${esc(e.event?.action)}</b><small>${esc(e.event?.target)}</small></td><td>${status(String(e.event?.outcome||'').toUpperCase())}</td><td>${esc(e.event?.detail)}</td><td><code title="${esc(e.hash)}">${esc(String(e.hash).slice(0,12))}…</code></td></tr>`);
    const verdict=verify?(verify.valid?`<p class="notice success">Chain verified: ${esc(verify.entries)} entries, head ${esc(String(verify.headHash||'').slice(0,16))}… (${fmt(verify.verifiedAt)})</p>`:`<p class="notice failure">Chain broken at ${esc(verify.brokenAtSeq??verify.brokenAtLine)}: ${esc(verify.reason)}</p>`):'';
    return panel('Audit ledger',`Append-only and hash-chained · ${data.total} matching entries · retention ${data.policy.maxEntries} entries / ${data.policy.maxAgeDays} days`,`${verdict}<form class="prod-search" data-prod-form="ledger">${field('Action',input('action',f.action||'','search','placeholder="rollout"'))}${field('Actor',input('actor',f.actor||'','search'))}${field('Target',input('target',f.target||'','search'))}<button class="primary" type="submit">Filter</button></form>${prodTable(['#','Time','Actor','Action','Outcome','Detail','Hash'],rows,'No ledger entries.')}`,
      `<div class="prod-row-actions">${prodButton('Verify chain','ledger-verify','','','primary')}${prodButton('Export CSV','ledger-export','csv')}${prodButton('Export JSON','ledger-export','json')}${prodButton('Retention','ledger-policy')}</div>`);
  },

  async backups(){
    const data=await api('/api/production/backups');
    const rows=data.backups.map(b=>`<tr><td><code>${esc(b.name)}</code></td><td>${esc(prodNumber(b.bytes/1024,1))} KB</td><td class="prod-row-actions">${prodButton('Download','backup-download',b.name)}</td></tr>`);
    return panel('Control Plane state backups',`${data.intervalHours?`Scheduled every ${data.intervalHours} h`:'Scheduled backups are off (MINA_ADMIN_BACKUP_INTERVAL_HOURS)'} · keeping ${data.keep}. The secret key is never included.`,prodTable(['Backup','Size','Actions'],rows,'No backups stored on this Control Plane yet.'),`<div class="prod-row-actions">${prodButton('Back up now','backup-new','','','primary')}${prodButton('Restore…','backup-restore','','','danger')}</div>`);
  },
};

// ------------------------------------------------------------------ actions
function prodPackageOptions(){return (state.applications||[]).map(p=>[p.packageId,`${p.applicationName} · ${p.packageId}${prodTech()?` · ${teamName(p.teamId)}`:''}`])}
function prodDetail(rows){return `<dl class="prod-detail">${rows.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${v}</dd>`).join('')}</dl>`}
async function prodAfter(message){toast(message);await prodLoad()}

// One form for a new and an existing alert rule; what the form does not show is kept.
function prodRuleFields(rule){return Object.fromEntries(['name','metric','operator','threshold','windowSeconds','minEvents','forSeconds','severity','dataPlaneId','deploymentId','teamId','environment','channelIds','repeatSeconds','escalateAfterSeconds','escalationChannelIds','notifyResolved','enabled'].filter(key=>key in rule).map(key=>[key,rule[key]]))}
function prodRuleForm(rule={}){
  const metrics=prod.cache.metrics||[],channels=(prod.cache.channels||[]).map(c=>[c.id,`${c.name} (${c.type})`]);
  const deployments=(state.deployments||[]).filter(x=>x.state!=='UNDEPLOYED'||x.id===rule.deploymentId);
  return `<div class="form-grid">${field('Name',input('name',rule.name||'','text','required maxlength="160"'))}${field('Metric',select('metric',metrics.map(m=>[m.metric,`${m.metric} — ${m.description}`]),rule.metric||metrics[0]?.metric))}${field('Operator',select('operator',[['','Default'],['>=','≥'],['>','>'],['<=','≤'],['<','<']],rule.operator||''))}${field('Threshold',input('threshold',rule.threshold??'','number','step="any" placeholder="Metric default"'))}${field('Window (s)',input('windowSeconds',rule.windowSeconds??300,'number','min="60" max="86400"'),'Error rate, latency and traffic metrics')}${field('Min events',input('minEvents',rule.minEvents??10,'number','min="1"'))}${field('Pending for (s)',input('forSeconds',rule.forSeconds??0,'number','min="0" max="86400"'),'Breach must last this long before firing')}${field('Severity',select('severity',[['info','Info'],['warning','Warning'],['critical','Critical']],rule.severity||'warning'))}${field('Machine',select('dataPlaneId',[['','All'],...(state.dataPlanes||[]).map(p=>[p.id,p.name])],rule.dataPlaneId||''))}${field('Deployment',select('deploymentId',[['','All'],...deployments.map(d=>[d.id,`${d.application} · ${d.environment}`])],rule.deploymentId||''))}${field('Repeat every (s)',input('repeatSeconds',rule.repeatSeconds??0,'number','min="0"'),'0 = notify once')}${field('Escalate after (s)',input('escalateAfterSeconds',rule.escalateAfterSeconds??0,'number','min="0"'),'0 = no escalation')}</div>`
    +`<div class="prod-row-actions">${prodButton('Check against now','rule-preview')}</div><div data-rule-preview role="status"></div>`
    +`<fieldset class="prod-fieldset"><legend>Notify</legend>${checklist('channelIds',channels,rule.channelIds||[])}</fieldset><fieldset class="prod-fieldset"><legend>Escalate to</legend>${checklist('escalationChannelIds',channels,rule.escalationChannelIds||[])}</fieldset>${checkbox('notifyResolved','Notify when resolved',rule.notifyResolved!==false)}${checkbox('enabled','Rule is on',rule.enabled!==false)}`;
}
function prodRulePayload(form,rule={}){return {...prodRuleFields(rule),name:formValue(form,'name'),metric:formValue(form,'metric'),operator:formValue(form,'operator')||null,threshold:formNumber(form,'threshold'),windowSeconds:formNumber(form,'windowSeconds')||300,minEvents:formNumber(form,'minEvents')||1,forSeconds:formNumber(form,'forSeconds')||0,severity:formValue(form,'severity'),dataPlaneId:formValue(form,'dataPlaneId')||null,deploymentId:formValue(form,'deploymentId')||null,repeatSeconds:formNumber(form,'repeatSeconds')||0,escalateAfterSeconds:formNumber(form,'escalateAfterSeconds')||0,channelIds:formList(form,'channelIds'),escalationChannelIds:formList(form,'escalationChannelIds'),notifyResolved:formChecked(form,'notifyResolved'),enabled:formChecked(form,'enabled')}}
function prodRulePreview(r){
  const value=x=>x.value==null?'No data':`${prodNumber(x.value,2)}${r.unit==='%'||r.unit==='x'?r.unit:r.unit?` ${r.unit}`:''}`;
  const rows=(r.items||[]).slice(0,20).map(x=>`<tr><td>${esc(x.name)}</td><td>${esc(value(x))}</td><td>${x.breach?status('ALERT'):x.value==null?status('NO DATA'):status('OK')}</td></tr>`);
  return `<p class="notice ${r.breaches?'failure':'success'}">${r.breaches?`${esc(r.breaches)} of ${esc(r.targets)} would raise an alert now`:r.targets?`None of ${esc(r.targets)} would raise an alert now`:'This rule watches nothing at the moment'}${r.noData?` · ${esc(r.noData)} without data`:''}. Limit: ${esc(r.operator)} ${esc(r.threshold)} ${esc(r.unit||'')}</p>${rows.length?prodTable(['Target','Now','Result'],rows,''):''}${r.targets>20?`<p class="prod-muted">The first 20 of ${esc(r.targets)}, alerts first.</p>`:''}`;
}
// The same form for a new and an existing channel. Secrets are never shown: an empty field keeps them.
function prodChannelForm(c=null){
  const config=c?.config||{},keep=c?' Leave empty to keep the stored one.':'',type=c?.type||'webhook';
  return `<div class="form-grid">${field('Name',input('name',c?.name||'','text','required maxlength="120"'))}${field('Type',select('type',[['webhook','Webhook (HMAC signed)'],['slack','Slack incoming webhook'],['teams','Microsoft Teams incoming webhook'],['pagerduty','PagerDuty (Events API v2)'],['opsgenie','Opsgenie (Alert API)'],['email','Email (SMTP)']],type,`data-prod-channel-type ${c?'disabled':''}`))}${field('Minimum severity',select('minSeverity',[['info','Info'],['warning','Warning'],['critical','Critical']],c?.minSeverity||'info'))}</div>`
    +(c?checkbox('enabled','Enabled',c.enabled!==false):'')
    +`<fieldset class="prod-fieldset"><legend>Events</legend>${checklist('events',PROD_EVENT_KINDS,c?c.events||[]:PROD_DEFAULT_EVENTS)}</fieldset>`
    +`<div data-channel-kind="http">${field('Webhook URL',input('url','','url','maxlength="2048" autocomplete="off" placeholder="https://hooks.example.com/…"'),`Stored encrypted and never shown again.${keep}`)}${field('Signing secret (webhook only)',input('signingSecret','','password','autocomplete="new-password" maxlength="512"'),`Receivers verify X-MINA-Signature = sha256=HMAC(secret, timestamp + "." + body).${keep}`)}</div>`
    +`<div data-channel-kind="incident" hidden><div class="form-grid">${field('Integration key',input('integrationKey','','password','autocomplete="off" maxlength="256"'),`PagerDuty routing key or Opsgenie API key; stored encrypted and never shown again.${keep}`)}${field('Region',select('region',[['us','US'],['eu','EU']],config.region||'us'))}</div><p class="notice">Firing alerts open an incident; the resolve event closes the same incident (deduplicated per rule and target).</p></div>`
    +`<div data-channel-kind="email" hidden><div class="form-grid">${field('SMTP host',input('smtpHost',config.smtpHost||'','text','maxlength="255"'))}${field('Port',input('smtpPort',config.smtpPort??'','number','min="1" max="65535" placeholder="587"'))}${field('Security',select('smtpSecurity',[['starttls','STARTTLS'],['ssl','TLS (SMTPS)'],['none','None (trusted relay only)']],config.smtpSecurity||'starttls'))}${field('Username',input('smtpUsername',config.smtpUsername||'','text','autocomplete="off"'))}${field('Password',input('smtpPassword','','password','autocomplete="new-password"'),keep.trim())}${field('From',input('fromAddress',config.fromAddress||'','email'))}</div>${field('To (comma separated)',input('toAddresses',(config.toAddresses||[]).join(', '),'text'))}${field('Subject starts with',input('subjectPrefix',config.subjectPrefix??'[MINA]','text','maxlength="60"'))}</div>`;
}
function prodChannelSync(){setTimeout(()=>{const form=document.querySelector('.prod-dialog form');if(!form?.elements.type)return;const sync=()=>{const type=form.elements.type.value,kind=type==='email'?'email':['pagerduty','opsgenie'].includes(type)?'incident':'http';form.querySelectorAll('[data-channel-kind]').forEach(section=>section.hidden=section.dataset.channelKind!==kind)};form.elements.type.addEventListener('change',sync);sync()},0)}
function prodChannelPayload(form,c=null){
  const type=c?.type||formValue(form,'type'),payload={name:formValue(form,'name'),type,events:formList(form,'events'),minSeverity:formValue(form,'minSeverity'),enabled:c?formChecked(form,'enabled'):true};
  if(type==='email')return Object.assign(payload,{smtpHost:formValue(form,'smtpHost'),smtpPort:formNumber(form,'smtpPort'),smtpSecurity:formValue(form,'smtpSecurity'),smtpUsername:formValue(form,'smtpUsername'),smtpPassword:form.elements.smtpPassword.value||null,fromAddress:formValue(form,'fromAddress'),toAddresses:formValue(form,'toAddresses').split(',').map(x=>x.trim()).filter(Boolean),subjectPrefix:formValue(form,'subjectPrefix')});
  if(['pagerduty','opsgenie'].includes(type))return Object.assign(payload,{integrationKey:form.elements.integrationKey.value||null,region:formValue(form,'region')});
  return Object.assign(payload,{url:formValue(form,'url')||null,signingSecret:type==='webhook'?(form.elements.signingSecret.value||null):null});
}

const PROD_ACTIONS={
  tab(id){prod.tab=id;renderProduction()},
  refresh(){prodLoad()},

  async 'rollout-new'(){
    const packages=prodPackageOptions();if(!packages.length){toast('Upload a package version first',true);return}
    const running=(state.deployments||[]).filter(x=>x.state==='RUNNING');
    const body=field('Target version',select('targetPackageId',packages,packages[0][0],'data-prod-filter="rollout"'),'Only running deployments of the same application are listed')
      +`<fieldset class="prod-fieldset"><legend>Deployments (in wave order)</legend><div data-prod-deployments>${checklist('deploymentIds',[])}</div></fieldset>`
      +`<div class="form-grid">${field('Strategy',select('strategy',[['canary','Canary first, then batches'],['staged','Equal batches'],['all-at-once','All at once']],'canary'))}${field('Canary deployments',input('canaryCount','1','number','min="1" max="100"'))}${field('Batch size',input('batchSize','','number','min="1" max="100" placeholder="All remaining"'))}${field('Bake time (s)',input('bakeSeconds','120','number','min="0" max="86400"'),'Each wave must stay healthy this long')}${field('Health timeout (s)',input('healthTimeoutSeconds','300','number','min="0" max="86400"'))}${field('Max error rate %',input('maxErrorRatePercent','','number','min="0" max="100" step="0.1" placeholder="No limit"'))}${field('Max latency p95 (ms)',input('maxLatencyP95Ms','','number','min="1" placeholder="No limit"'))}${field('Min events for data gates',input('minEvents','20','number','min="1"'))}</div>`
      +checkbox('autoRollback','Roll back automatically when a gate fails',true)+checkbox('approvalBetweenWaves','Wait for approval between waves',false)+checkbox('allowDegraded','Accept DEGRADED health',false)+field('Name',input('name','','text','maxlength="160" placeholder="Optional"'));
    const refresh=form=>{const pkg=(state.applications||[]).find(p=>p.packageId===formValue(form,'targetPackageId'));const options=running.filter(d=>pkg?.applicationId&&d.applicationId===pkg.applicationId&&d.packageId!==pkg.packageId&&d.teamId===pkg.teamId).map(d=>[d.id,`${d.application} · ${d.environment} · ${planeName(d.dataPlaneId||d.machine)} · ${d.packageId}`]);form.querySelector('[data-prod-deployments]').innerHTML=checklist('deploymentIds',options)};
    setTimeout(()=>{const form=document.querySelector('.prod-dialog form');if(form){refresh(form);form.elements.targetPackageId.addEventListener('change',()=>refresh(form))}},0);
    const result=await prodDialog('New staged rollout',body,{submit:'Start rollout',wide:true,onSubmit:form=>{const ids=formList(form,'deploymentIds');if(!ids.length)throw Error('Select at least one running deployment');
      return prodJson('/api/production/rollouts',{name:formValue(form,'name'),targetPackageId:formValue(form,'targetPackageId'),deploymentIds:ids,strategy:formValue(form,'strategy'),canaryCount:formNumber(form,'canaryCount')||1,batchSize:formNumber(form,'batchSize'),bakeSeconds:formNumber(form,'bakeSeconds')??120,healthTimeoutSeconds:formNumber(form,'healthTimeoutSeconds')??300,autoRollback:formChecked(form,'autoRollback'),approvalBetweenWaves:formChecked(form,'approvalBetweenWaves'),gates:{requireHealthy:true,allowDegraded:formChecked(form,'allowDegraded'),requireHeartbeat:true,maxErrorRatePercent:formNumber(form,'maxErrorRatePercent'),maxLatencyP95Ms:formNumber(form,'maxLatencyP95Ms'),minEvents:formNumber(form,'minEvents')||20}})}});
    if(result)await prodAfter('Rollout started');
  },
  async 'rollout-view'(id){
    const r=await api(`/api/production/rollouts/${encodeURIComponent(id)}`);
    const waves=r.waves.map(w=>`<section class="prod-wave"><h3>Wave ${esc(w.index+1)} ${status(w.status)}</h3><ul>${w.deploymentIds.map(d=>`<li>${esc(r.deployments[d]?.application||d)} — ${status(r.deployments[d]?.status)} <small>from ${esc(r.deployments[d]?.previousPackageId)}${r.deployments[d]?.error?` · ${esc(r.deployments[d].error)}`:''}</small></li>`).join('')}</ul>${(w.gateResults||[]).length?`<ul class="prod-gates">${w.gateResults.map(g=>`<li class="${g.passed===false?'prod-bad':g.passed?'prod-ok':''}"><b>${esc(g.gate)}</b> ${esc(g.detail)}</li>`).join('')}</ul>`:''}</section>`).join('');
    const events=(r.events||[]).slice().reverse().map(e=>`<li class="prod-event ${esc(e.level)}"><time>${fmt(e.time)}</time> ${esc(e.message)}</li>`).join('');
    await prodDialog(r.name,prodDetail([['Status',status(r.status)],['Target',esc(r.targetPackageId)],['Strategy',esc(r.strategy)],['Bake / health timeout',`${esc(r.bakeSeconds)} s / ${esc(r.healthTimeoutSeconds)} s`],['Auto rollback',esc(r.autoRollback?'yes':'no')],['Started by',esc(r.createdBy?.name)]])+waves+`<h3>Events</h3><ul class="prod-events">${events}</ul>`,{wide:true});
  },
  async 'rollout-promote'(id){await prodComment('Promote to the next wave','Comment',c=>prodJson(`/api/production/rollouts/${encodeURIComponent(id)}/promote`,{comment:c}),'Promote');},
  async 'rollout-abort'(id){
    const result=await prodDialog('Abort rollout',field('Reason',`<textarea name="comment" rows="3" maxlength="1000"></textarea>`)+checkbox('rollback','Also roll back deployments that were already upgraded',true),{submit:'Abort',onSubmit:form=>prodJson(`/api/production/rollouts/${encodeURIComponent(id)}/abort`,{comment:formValue(form,'comment'),rollback:formChecked(form,'rollback')})});
    if(result){toast('Abort requested');setTimeout(prodLoad,1500)}
  },
  async 'rollout-rollback'(id){await prodComment('Roll back rollout','Reason',c=>prodJson(`/api/production/rollouts/${encodeURIComponent(id)}/rollback`,{comment:c}),'Roll back');},

  async 'promotion-new'(){
    const packages=prodPackageOptions(),stages=(prod.cache.pipeline?.stages||[]).map(s=>[s.name,`${s.name} (${s.environment})`]);
    if(!packages.length){toast('Upload a package version first',true);return}
    const result=await prodDialog('Request promotion',field('Version',select('packageId',packages,packages[0][0]))+field('Promote to stage',select('toStage',stages,stages[stages.length-1]?.[0]))+field('Change reference / comment',`<textarea name="comment" rows="3" maxlength="2000" placeholder="CHG-1234: release notes"></textarea>`),
      {submit:'Request',onSubmit:form=>{const pkg=(state.applications||[]).find(p=>p.packageId===formValue(form,'packageId'));return prodJson('/api/production/promotions',{packageId:formValue(form,'packageId'),toStage:formValue(form,'toStage'),teamId:pkg?.teamId,comment:formValue(form,'comment')})}});
    if(result)await prodAfter(`Promotion ${result.status==='APPROVED'?'approved automatically':'waiting for approval'}`);
  },
  async 'promotion-view'(id){
    const p=await api(`/api/production/promotions/${encodeURIComponent(id)}`);
    await prodDialog(`Promotion ${p.packageId} → ${p.toStage}`,prodDetail([['Status',status(p.status)],['Requested by',`${esc(p.requestedBy?.name)} · ${fmt(p.requestedAt)}`],['Comment',esc(p.comment||'—')],['Rollout',esc(p.rolloutId||'—')]])
      +`<h3>Checks</h3><ul class="prod-gates">${p.checks.map(c=>`<li class="${c.passed?'prod-ok':'prod-bad'}"><b>${esc(c.check)}</b> ${esc(c.detail)}</li>`).join('')}</ul>`
      +`<h3>Approvals</h3><ul>${p.approvals.map(a=>`<li>${esc(a.decision)} by ${esc(a.by?.name)} (${esc(a.by?.principalId||'')}) · ${fmt(a.at)} ${esc(a.comment)}</li>`).join('')||'<li>None yet</li>'}</ul>`
      +`<h3>History</h3><ul class="prod-events">${p.history.map(h=>`<li><time>${fmt(h.time)}</time> <b>${esc(h.event)}</b> ${esc(h.actor)} ${esc(h.detail)}</li>`).join('')}</ul>`,{wide:true});
  },
  async 'promotion-approve'(id){await prodComment('Approve promotion','Approval comment (for example the change ticket)',c=>prodJson(`/api/production/promotions/${encodeURIComponent(id)}/approve`,{comment:c}),'Approve');},
  async 'promotion-reject'(id){await prodComment('Reject promotion','Reason',c=>prodJson(`/api/production/promotions/${encodeURIComponent(id)}/reject`,{comment:c}),'Reject');},
  async 'promotion-cancel'(id){await prodComment('Cancel promotion','Reason',c=>prodJson(`/api/production/promotions/${encodeURIComponent(id)}/cancel`,{comment:c}),'Cancel promotion');},
  async 'promotion-execute'(id){if(!confirm('Run the required checks again and start the rollout for this promotion?'))return;try{await prodJson(`/api/production/promotions/${encodeURIComponent(id)}/execute`,{});await prodAfter('Promotion executing')}catch(error){toast(error.message,true)}},
  async 'pipeline-edit'(){
    const current=JSON.stringify({stages:prod.cache.pipeline?.stages||[]},null,2);
    const result=await prodDialog('Edit promotion pipeline',field('Stages (JSON)',`<textarea name="pipeline" rows="18" spellcheck="false" class="prod-code">${esc(current)}</textarea>`,'Each stage: name, environment, requiredApprovals, allowSelfApproval, requireSourceHealthy, requireNoFiringAlerts, rollout {strategy, bakeSeconds, approvalBetweenWaves, autoRollback}'),
      {submit:'Save pipeline',wide:true,onSubmit:form=>{let value;try{value=JSON.parse(formValue(form,'pipeline'))}catch{throw Error('The pipeline is not valid JSON')}return prodJson('/api/production/promotion-pipeline',value,'PUT')}});
    if(result)await prodAfter('Pipeline saved');
  },

  async 'rule-new'(){
    const result=await prodDialog('New alert rule',prodRuleForm(),{submit:'Create rule',wide:true,onSubmit:form=>prodJson('/api/production/alert-rules',prodRulePayload(form))});
    if(result)await prodAfter('Alert rule created');
  },
  async 'rule-edit'(id){
    const rule=(prod.cache.rules||[]).find(x=>x.id===id);if(!rule)return;
    const result=await prodDialog(`Edit ${rule.name}`,prodRuleForm(rule),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/production/alert-rules/${encodeURIComponent(id)}`,prodRulePayload(form,rule),'PUT')});
    if(result)await prodAfter('Alert rule saved');
  },
  async 'rule-switch'(id){
    const rule=(prod.cache.rules||[]).find(x=>x.id===id);if(!rule)return;const on=rule.enabled===false;
    if(!on&&rule.firing&&!confirm('Switch this alert rule off? Its firing incidents are resolved.'))return;
    try{await prodJson(`/api/production/alert-rules/${encodeURIComponent(id)}`,{...prodRuleFields(rule),enabled:on},'PUT');await prodAfter(on?'Alert rule switched on':'Alert rule switched off')}catch(error){toast(error.message,true)}
  },
  async 'rule-preview'(id,button){
    const form=button.closest('form'),box=form.querySelector('[data-rule-preview]');button.disabled=true;box.textContent='Checking…';
    try{const r=await prodJson('/api/production/alert-rules/preview',{...prodRulePayload(form),name:formValue(form,'name')||'Preview'});box.innerHTML=prodRulePreview(r)}
    catch(error){box.innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
    finally{button.disabled=false}
  },
  async 'rule-delete'(id){if(!confirm('Delete this alert rule? Its firing incidents are resolved.'))return;try{await api(`/api/production/alert-rules/${encodeURIComponent(id)}`,{method:'DELETE'});await prodAfter('Alert rule deleted')}catch(error){toast(error.message,true)}},
  async 'rules-evaluate'(){try{const r=await prodJson('/api/production/alert-rules/evaluate',{});await prodAfter(`Evaluated ${r.rules} rule(s): ${r.firing} firing, ${r.pending} pending`)}catch(error){toast(error.message,true)}},
  async 'incident-ack'(id){await prodComment('Acknowledge incident','Comment',c=>prodJson(`/api/production/alert-incidents/${encodeURIComponent(id)}/acknowledge`,{comment:c}),'Acknowledge');},

  async 'channel-new'(){
    prodChannelSync();
    const result=await prodDialog('New notification channel',prodChannelForm(),{submit:'Create channel',wide:true,onSubmit:form=>prodJson('/api/production/notification-channels',prodChannelPayload(form))});
    if(result)await prodAfter('Channel created');
  },
  async 'channel-edit'(id){
    const c=(prod.cache.channels||[]).find(x=>x.id===id);if(!c)return;prodChannelSync();
    const result=await prodDialog(`Edit ${c.name}`,prodChannelForm(c),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/production/notification-channels/${encodeURIComponent(id)}`,prodChannelPayload(form,c),'PUT')});
    if(result)await prodAfter('Channel saved');
  },
  async 'channel-retry'(id){
    const r=await prodJson(`/api/production/notification-channels/${encodeURIComponent(id)}/retry`,{});
    await prodLoad();toast(r.waiting?`Still not reachable: ${r.waiting} message(s) wait`:'All waiting messages were sent',Boolean(r.waiting));
  },
  async 'delivery-resend'(id){
    const r=await prodJson(`/api/production/notification-deliveries/${encodeURIComponent(id)}/resend`,{});
    await prodLoad();toast(r.status==='DELIVERED'?'Sent':`Not sent: ${r.error||r.status}`,r.status!=='DELIVERED');
  },
  async 'channel-events'(id){
    const c=(prod.cache.channels||[]).find(x=>x.id===id);if(!c)return;
    const body=`<div class="form-grid">${field('Minimum severity',select('minSeverity',[['info','Info'],['warning','Warning'],['critical','Critical']],c.minSeverity||'info'))}</div>${checkbox('enabled','Enabled',c.enabled!==false)}<fieldset class="prod-fieldset"><legend>Events</legend>${checklist('events',PROD_EVENT_KINDS,c.events||[])}</fieldset><p class="prod-muted">The target, secrets and SMTP settings are kept.</p>`;
    const result=await prodDialog(`Events for ${c.name}`,body,{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/production/notification-channels/${encodeURIComponent(id)}/subscriptions`,{events:formList(form,'events'),minSeverity:formValue(form,'minSeverity'),enabled:formChecked(form,'enabled')},'PUT')});
    if(result)await prodAfter('Channel events saved');
  },
  async 'channel-test'(id){try{await prodJson(`/api/production/notification-channels/${encodeURIComponent(id)}/test`,{});toast('Test notification queued');setTimeout(prodLoad,2000)}catch(error){toast(error.message,true)}},
  async 'channel-delete'(id){if(!confirm('Delete this notification channel?'))return;try{await api(`/api/production/notification-channels/${encodeURIComponent(id)}`,{method:'DELETE'});await prodAfter('Channel deleted')}catch(error){toast(error.message,true)}},

  async 'window-new'(){
    const start=new Date(),end=new Date(Date.now()+2*3600*1000),deployments=(state.deployments||[]).filter(x=>x.state!=='UNDEPLOYED');
    const body=`<div class="form-grid">${field('Name',input('name','','text','required maxlength="120"'))}${field('Starts',input('startsAt',prodLocal(start),'datetime-local','required'))}${field('Ends',input('endsAt',prodLocal(end),'datetime-local','required'))}</div>${checkbox('suppressAlerts','Silence alert notifications',true)}${checkbox('freezeChanges','Freeze changes (deploy, start, restart, configure, rollouts, promotions)',false)}`
      +`<fieldset class="prod-fieldset"><legend>Machines (none selected = everything)</legend>${checklist('dataPlaneIds',(state.dataPlanes||[]).map(p=>[p.id,p.name]))}</fieldset><fieldset class="prod-fieldset"><legend>Deployments</legend>${checklist('deploymentIds',deployments.map(d=>[d.id,`${d.application} · ${d.environment}`]))}</fieldset>${field('Comment',`<textarea name="comment" rows="2" maxlength="1000"></textarea>`)}`;
    const result=await prodDialog('Schedule maintenance window',body,{submit:'Schedule',wide:true,onSubmit:form=>prodJson('/api/production/maintenance-windows',{name:formValue(form,'name'),startsAt:prodIso(formValue(form,'startsAt')),endsAt:prodIso(formValue(form,'endsAt')),suppressAlerts:formChecked(form,'suppressAlerts'),freezeChanges:formChecked(form,'freezeChanges'),dataPlaneIds:formList(form,'dataPlaneIds'),deploymentIds:formList(form,'deploymentIds'),comment:formValue(form,'comment')})});
    if(result)await prodAfter('Maintenance window scheduled');
  },
  async 'window-edit'(id){
    const w=(prod.cache.windows||[]).find(x=>x.id===id);if(!w)return;const started=w.status==='ACTIVE';
    const body=`<div class="form-grid">${field('Name',input('name',w.name,'text','required maxlength="120"'))}${field('Starts',input('startsAt',prodLocal(new Date(w.startsAt)),'datetime-local',started?'disabled':'required'),started?'Already started':'')}${field('Ends',input('endsAt',prodLocal(new Date(w.endsAt)),'datetime-local','required'))}</div>${checkbox('suppressAlerts','Silence alert notifications',w.suppressAlerts)}${checkbox('freezeChanges','Freeze changes (deploy, start, restart, configure, rollouts, promotions)',w.freezeChanges)}${field('Comment',`<textarea name="comment" rows="2" maxlength="1000">${esc(w.comment||'')}</textarea>`)}<p class="prod-muted">Machines and deployments stay as they are. Schedule another window for a different scope.</p>`;
    const result=await prodDialog(`Change ${w.name}`,body,{submit:'Save',onSubmit:form=>prodJson(`/api/production/maintenance-windows/${encodeURIComponent(id)}`,{name:formValue(form,'name'),startsAt:started?w.startsAt:prodIso(formValue(form,'startsAt')),endsAt:prodIso(formValue(form,'endsAt')),suppressAlerts:formChecked(form,'suppressAlerts'),freezeChanges:formChecked(form,'freezeChanges'),comment:formValue(form,'comment')},'PUT')});
    if(result)await prodAfter('Maintenance window changed');
  },
  async 'window-cancel'(id){if(!confirm('Cancel this maintenance window now?'))return;try{await prodJson(`/api/production/maintenance-windows/${encodeURIComponent(id)}/cancel`,{});await prodAfter('Window cancelled')}catch(error){toast(error.message,true)}},

  async 'slo-new'(){
    const deployments=(state.deployments||[]).filter(x=>x.state!=='UNDEPLOYED');if(!deployments.length){toast('Deploy an application first',true);return}
    const body=prodSloForm({},field('Deployment',select('deploymentId',deployments.map(d=>[d.id,`${d.application} · ${d.environment}`]),deployments[0].id)));
    const result=await prodDialog('New service level objective',body,{submit:'Create SLO',onSubmit:form=>prodJson('/api/production/slos',{...prodSloPayload(form),deploymentId:formValue(form,'deploymentId')})});
    if(result)await prodAfter('SLO created');
  },
  async 'slo-edit'(id){
    const s=(prod.cache.slos||[]).find(x=>x.id===id);if(!s)return;
    const result=await prodDialog(`Edit ${s.name}`,`<p class="prod-muted">${esc(s.application||s.deploymentId)} · ${esc(s.environment||'')}. The recorded jobs are measured again with the new target.</p>`+prodSloForm(s),{submit:'Save',onSubmit:form=>prodJson(`/api/production/slos/${encodeURIComponent(id)}`,prodSloPayload(form),'PUT')});
    if(result)await prodAfter('SLO saved');
  },
  async 'slo-delete'(id){if(!confirm('Delete this SLO?'))return;try{await api(`/api/production/slos/${encodeURIComponent(id)}`,{method:'DELETE'});await prodAfter('SLO deleted')}catch(error){toast(error.message,true)}},

  async 'tracking-view'(id,button){
    const correlation=button.dataset.correlation;const t=await api(`/api/production/tracking/${encodeURIComponent(id)}/jobs/${encodeURIComponent(correlation)}`);
    await prodDialog(`Job ${correlation}`,prodDetail([['Application',esc(t.application)],['Status',status(t.status)],['Activity time',`${esc(prodNumber(t.activityTimeMs))} ms`]])+prodTable(['Time','Task','Activity','Type','Operation','Duration (ms)','Worker','Result'],t.activities.map(a=>`<tr><td>${fmt(a.time)}</td><td>${esc(a.taskId)}</td><td><b>${esc(a.activityName)}</b><small>${esc(a.activityId)}</small></td><td>${esc(a.activityType)}</td><td>${esc(a.operation)}</td><td>${esc(prodNumber(a.durationMs))}</td><td>${esc(a.instance)}</td><td>${a.failed?status('FAILED'):status('OK')}</td></tr>`),'No activities.'),{wide:true});
  },

  async 'expiry-new'(){
    const result=await prodDialog('Track expiry',prodExpiryForm(),{submit:'Track',wide:true,onSubmit:form=>prodJson('/api/production/expiry',prodExpiryPayload(form))});
    if(result)await prodAfter('Tracking started');
  },
  async 'expiry-edit'(id){
    const item=(prod.cache.expiry||[]).find(x=>x.id===id);if(!item||prodExpiryManaged(item))return;
    const result=await prodDialog(`Edit or renew ${item.name}`,`<p class="prod-muted">Currently expires ${esc(fmt(item.expiresAt))}. Enter a new date or paste the renewed certificate to renew; leave both empty to keep the date.</p>`+prodExpiryForm(item),
      {submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/production/expiry/${encodeURIComponent(id)}`,prodExpiryPayload(form),'PUT')});
    if(result)await prodAfter(result.expiresAt!==item.expiresAt?'Renewed':'Saved');
  },
  async 'expiry-delete'(id){if(!confirm('Stop tracking this item?'))return;try{await api(`/api/production/expiry/${encodeURIComponent(id)}`,{method:'DELETE'});await prodAfter('Tracking stopped')}catch(error){toast(error.message,true)}},

  async 'drift-reconcile'(id){if(!confirm('Apply the Control Plane action (redeploy, start or restart) that removes this drift?'))return;try{const r=await prodJson(`/api/production/drift/${encodeURIComponent(id)}/reconcile`,{});await prodAfter(`Reconcile: ${r.action||'nothing to do'}`)}catch(error){toast(error.message,true)}},

  async 'ledger-verify'(){try{prod.cache.ledgerVerify=await api('/api/production/audit-ledger/verify');await prodLoad()}catch(error){toast(error.message,true)}},
  async 'ledger-export'(format){try{await prodDownload('/api/production/audit-ledger/export'+prodQuery({format,...(prod.cache.ledgerFilter||{})}),`mina-audit-ledger.${format}`)}catch(error){toast(error.message,true)}},
  async 'ledger-policy'(){
    const p=await api('/api/production/audit-ledger/policy');
    const result=await prodDialog('Ledger retention',`<div class="form-grid">${field('Keep at most (entries)',input('maxEntries',p.maxEntries,'number','min="1000" max="5000000"'))}${field('Keep at most (days)',input('maxAgeDays',p.maxAgeDays,'number','min="1" max="3650"'))}${field('Archived segments to keep',input('archiveSegments',p.archiveSegments,'number','min="0" max="1000"'))}</div><p class="notice">Removed entries are archived (gzip) and the chain anchor is kept, so the remaining ledger still verifies.</p>`,
      {submit:'Save',onSubmit:form=>prodJson('/api/production/audit-ledger/policy',{maxEntries:formNumber(form,'maxEntries'),maxAgeDays:formNumber(form,'maxAgeDays'),archiveSegments:formNumber(form,'archiveSegments')},'PUT')});
    if(result)await prodAfter(`Retention saved; ${result.compaction?.removed||0} entries archived`);
  },

  async 'backup-new'(){
    const result=await prodDialog('Back up Control Plane state',checkbox('includePackages','Include package archives and Integration Libraries (larger)',false)+'<p class="notice">The secret key is not included. Keep it (or MINA_ADMIN_SECRET_KEY) safe separately: encrypted deployment secrets need it after a restore.</p>',
      {submit:'Back up now',onSubmit:form=>prodJson('/api/production/backups'+prodQuery({includePackages:formChecked(form,'includePackages')||''}),{})});
    if(result)await prodAfter(`Backup ${result.name} created`);
  },
  async 'backup-download'(name){try{await prodDownload(`/api/production/backups/${encodeURIComponent(name)}`,name)}catch(error){toast(error.message,true)}},
  async 'backup-restore'(){
    const upload=async(form,dry)=>{const file=form.elements.backup.files[0];if(!file)throw Error('Choose a backup file');const data=new FormData();data.append('file',file);const headers={};if(controlPlaneKey)headers['X-Admin-Key']=controlPlaneKey;const response=await request('/api/production/backups/restore'+prodQuery({dryRun:dry?'true':'false'}),{method:'POST',headers,body:data});const body=await response.json().catch(()=>({}));if(!response.ok)throw Error(apiErrorText(body.detail,response.statusText||`HTTP ${response.status}`));return body};
    const checked=await prodDialog('Restore Control Plane state',field('Backup archive',`<input type="file" name="backup" accept=".zip" required>`)+'<p class="notice">Step 1 validates the archive (checksums, safe paths) without changing anything.</p>',{submit:'Validate',onSubmit:form=>upload(form,true).then(r=>({...r,form}))});
    if(!checked)return;
    const file=checked.form.elements.backup.files[0];
    const confirmBody=prodDetail([['Created',fmt(checked.createdAt)],['Control Plane version',esc(checked.controlPlaneVersion)],['Files',esc(checked.files)],['Replaces',esc((checked.replaces||[]).slice(0,20).join(', '))],['Adds',esc((checked.adds||[]).slice(0,20).join(', ')||'—')]])+'<p class="notice failure">Restoring replaces the current state files. A safety snapshot is taken first. Restart the Control Plane afterwards.</p>';
    const done=await prodDialog('Confirm restore',confirmBody,{submit:'Restore now',onSubmit:async()=>{const data=new FormData();data.append('file',file);const headers={};if(controlPlaneKey)headers['X-Admin-Key']=controlPlaneKey;const response=await request('/api/production/backups/restore?dryRun=false',{method:'POST',headers,body:data});const body=await response.json().catch(()=>({}));if(!response.ok)throw Error(apiErrorText(body.detail,response.statusText||`HTTP ${response.status}`));return body}});
    if(done)await prodAfter(`Restored ${done.restored} files. Safety snapshot: ${done.safetySnapshot}. Restart the Control Plane.`);
  },
};
async function prodComment(title,label,send,submit){const result=await prodDialog(title,field(label,`<textarea name="comment" rows="3" maxlength="2000"></textarea>`),{submit,onSubmit:form=>send(formValue(form,'comment'))});if(result)await prodAfter(`${submit} recorded`)}

const prodBusy=new WeakSet();
document.addEventListener('click',event=>{
  const button=event.target.closest('[data-prod]');if(!button||button.closest('dialog.prod-dialog')&&!button.closest('.prod-body'))return;
  const handler=PROD_ACTIONS[button.dataset.prod];if(!handler)return;event.preventDefault();
  if(prodBusy.has(button))return;prodBusy.add(button); // a double click does not send an action twice
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true)).finally(()=>prodBusy.delete(button));
});
document.addEventListener('submit',event=>{
  const form=event.target.closest('[data-prod-form]');if(!form)return;event.preventDefault();
  if(form.dataset.prodForm==='tracking'){const since=formValue(form,'since');prod.cache.trackingFilter={correlationId:formValue(form,'correlationId'),deploymentId:formValue(form,'deploymentId'),status:formValue(form,'status'),since:prodIso(since),sinceLocal:since};prod.cache.trackingSearched=true}
  if(form.dataset.prodForm==='ledger')prod.cache.ledgerFilter={action:formValue(form,'action'),actor:formValue(form,'actor'),target:formValue(form,'target')};
  prodLoad();
});
// Live tabs refresh while visible; never while a dialog is open.
prod.timer=setInterval(()=>{if(state.view==='production'&&['overview','rollouts','promotions','alerts','channels','drift'].includes(prod.tab)&&document.visibilityState==='visible'&&!document.querySelector('dialog[open]'))prodLoad()},10000);

pageMeta.production=['RUN & DELIVER','Rollouts & alerting','Staged rollouts, promotions, alerting, SLOs, tracking, maintenance and recovery for integration flows.'];
const previousProductionRender=render;
render=function(){return state.view==='production'?renderProduction():previousProductionRender()};
