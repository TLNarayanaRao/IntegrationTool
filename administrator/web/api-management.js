// API management console: catalog of the HTTP/REST/SOAP APIs exposed by running
// deployments, consumers with API keys and plans, access and lifecycle per API, and
// usage analytics. API: /api/api-management/*. Every value from the API is rendered
// through esc(); links are rendered only for http(s) URLs. Actions use data-apim
// attributes and one delegated click handler (no inline script). Dialogs reuse
// prodDialog() and the form helpers from production.js (viewport-sized, scrollable
// body, actions always visible), so this file must load after production.js.
const apim={tab:'catalog',serial:0,cache:{},filters:{q:'',environment:'',lifecycle:''},usage:{hours:24,consumerId:''}};
const APIM_TABS=[['catalog','API catalog'],['consumers','Consumers & keys'],['plans','Plans'],['usage','Usage analytics']];
const APIM_WINDOWS=[[1,'Last hour'],[24,'Last 24 hours'],[168,'Last 7 days'],[720,'Last 30 days']];
function apimTech(){return state.session?.teamId==='technology-team'}
function apimCanManage(){return apimTech()||(state.session?.roles||[]).includes('Application Manager')}
function apimButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-apim="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function apimTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table apim-table"><thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function apimUrl(value){return /^https?:\/\/[^\s"'<>]+$/i.test(String(value||''))?String(value):''}
function apimLink(value,label){const url=apimUrl(value);return url?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label||url)}</a>`:esc(label||value||'—')}
function apimMethod(method){const token=String(method||'').toLowerCase();return `<span class="apim-method ${/^[a-z]{3,7}$/.test(token)?token:''}">${esc(method)}</span>`}
function apimLifecycle(value){const token=String(value||'active');return `<span class="apim-life ${['active','deprecated','retired'].includes(token)?token:''}">${esc(token.toUpperCase())}</span>`}
function apimNumber(value,digits=1){return value==null?'—':Number(value).toLocaleString(undefined,{maximumFractionDigits:digits})}
function apimLimit(value){return value==null?'unlimited':apimNumber(value,0)}
function apimEntry(id){return (apim.cache.catalog?.apis||[]).find(x=>x.id===id)}
function apimTeamApis(teamId){return (apim.cache.catalog?.apis||[]).filter(x=>x.teamId===teamId)}

// ------------------------------------------------------------------- render
function renderApiManagement(){
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs" role="tablist" aria-label="API management">${APIM_TABS.map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===apim.tab}" class="${id===apim.tab?'active':''}" data-apim="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="apimPanel"><div class="empty">Loading…</div></div>`;
  apimLoad();
}
async function apimLoad(){
  const serial=++apim.serial,tab=apim.tab;
  try{let stats=null;const html=await APIM_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===apim.serial&&state.view==='apiManagement'&&q('#apimPanel')){if(stats)setStats(stats);q('#apimPanel').innerHTML=html}}
  catch(error){if(serial===apim.serial&&q('#apimPanel'))q('#apimPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function apimAfter(message){toast(message);await apimLoad()}
async function apimCatalog(){apim.cache.catalog=await api('/api/api-management/catalog');return apim.cache.catalog}

const APIM_RENDER={
  async catalog(){
    const data=await apimCatalog(),f=apim.filters,text=f.q.trim().toLowerCase();
    const apis=data.apis.filter(a=>(!f.environment||a.environment===f.environment)&&(!f.lifecycle||a.lifecycle===f.lifecycle)
      &&(!text||[a.route,a.application,a.taskName,a.environment,a.teamName,a.protocol].some(v=>String(v||'').toLowerCase().includes(text))));
    (this.setStats||setStats)([metric(data.apis.length,'APIS','Routes hosted by active deployments'),metric(data.apis.filter(a=>a.status==='RUNNING').length,'RUNNING'),
      metric(data.apis.filter(a=>a.settings.access==='key').length,'KEY REQUIRED'),metric(data.apis.filter(a=>a.lifecycle!=='active').length,'DEPRECATED / RETIRED')]);
    const filters=`<form class="apim-filters" data-apim-filter role="search" aria-label="Filter APIs"><label>Search<input name="q" value="${esc(f.q)}" placeholder="Path, application, task, team" autocomplete="off"></label><label>Environment${select('environment',[['','All'],...data.environments.map(e=>[e,e])],f.environment)}</label><label>Lifecycle${select('lifecycle',[['','All'],['active','Active'],['deprecated','Deprecated'],['retired','Retired']],f.lifecycle)}</label><button type="submit">Filter</button></form>`;
    const rows=apis.map(a=>{const running=a.endpoints.filter(e=>e.state==='RUNNING').length;
      return `<tr><td>${apimMethod(a.method)} <b class="apim-path">${esc(a.path)}</b><small>${esc(a.application)} · ${esc(a.taskName)} · ${esc(a.protocol)}${a.settings.description?` · ${esc(a.settings.description)}`:''}</small></td><td>${esc(a.environment)}<small>${esc(a.versions.join(', '))}</small></td><td>${esc(a.teamName)}</td><td>${status(a.status)}<small>${esc(running)} of ${esc(a.endpoints.length)} running</small></td><td>${a.settings.access==='key'?'<em class="prod-tag">API key</em>':'open'}<small>listener auth: ${esc(a.authentication)}</small></td><td>${apimLifecycle(a.lifecycle)}${a.settings.sunsetAt?`<small>sunset ${esc(fmt(a.settings.sunsetAt))}</small>`:''}</td><td class="prod-row-actions">${apimButton('Details','api-details',a.id)}${apimCanManage()?apimButton('Access','api-access',a.id)+apimButton('Lifecycle','api-lifecycle',a.id):''}${apimButton('OpenAPI','api-openapi',a.id)}</td></tr>`});
    return panel('API catalog','Every HTTP, REST and SOAP route that an active deployment hosts, with where it runs and how it is protected. Settings follow the application across versions of the same environment.',
      filters+apimTable(['API','Environment','Team','Status','Access','Lifecycle','Actions'],rows,data.apis.length?'No API matches the filter.':'No deployment hosts an HTTP listener yet.'),apimButton('Refresh','refresh'));
  },

  async consumers(){
    const [consumers,plans]=await Promise.all([api('/api/api-management/consumers'),api('/api/api-management/plans')]);
    apim.cache.consumers=consumers;apim.cache.plans=plans;
    const keys=consumers.flatMap(c=>c.keys);
    (this.setStats||setStats)([metric(consumers.filter(c=>c.status==='ACTIVE').length,'ACTIVE CONSUMERS'),metric(keys.filter(k=>k.status==='ACTIVE').length,'ACTIVE KEYS'),
      metric(keys.filter(k=>k.status==='EXPIRED').length,'EXPIRED KEYS'),metric(consumers.filter(c=>c.status==='SUSPENDED').length,'SUSPENDED')]);
    const keyRow=k=>`<li class="apim-key"><span><code>${esc(k.hint||k.id)}</code> ${status(k.status)} ${k.label?esc(k.label):''}<small>plan ${esc(k.planName||'none')} · ${k.environments?.length?esc(k.environments.join(', ')):'all environments'} · ${k.apiIds?.length?`${esc(k.apiIds.length)} API(s)`:'all team APIs'} · expires ${esc(fmt(k.expiresAt))}${k.callsToday!=null?` · today ${esc(k.callsToday)}${k.dailyQuota!=null?` / ${esc(k.dailyQuota)}`:''} calls`:''}</small></span><span class="prod-row-actions">${apimCanManage()?(k.status==='ACTIVE'?apimButton('Revoke','key-revoke',k.id,'danger'):apimButton('Delete','key-delete',k.id,'danger')):''}</span></li>`;
    const rows=consumers.map(c=>`<tr><td><b>${esc(c.name)}</b><small>${esc(c.description||'')}${c.contact?` · ${esc(c.contact)}`:''}</small></td><td>${esc(govTeamNameSafe(c.teamId))}</td><td>${status(c.status)}</td><td>${c.keys.length?`<ul class="apim-keys">${c.keys.map(keyRow).join('')}</ul>`:'<em>no keys</em>'}</td><td class="prod-row-actions">${apimCanManage()?(c.status==='ACTIVE'?apimButton('Issue key','key-new',c.id,'primary'):'')+apimButton('Edit','consumer-edit',c.id)+(c.status==='ACTIVE'?apimButton('Suspend','consumer-suspend',c.id):apimButton('Activate','consumer-activate',c.id))+apimButton('Delete','consumer-delete',c.id,'danger'):''}</td></tr>`);
    return panel('Consumers and API keys','Applications that call your APIs. Each key is shown once, stored as a hash and sent by the caller in the X-API-Key header. A key carries a plan, the environments and APIs it may call, and an expiry. Suspending a consumer stops all its keys.',
      apimTable(['Consumer','Team','Status','Keys','Actions'],rows,'No consumers yet. Register the applications that call your APIs.'),apimCanManage()?apimButton('New consumer','consumer-new','','primary'):'');
  },

  async plans(){
    const plans=await api('/api/api-management/plans');apim.cache.plans=plans;
    (this.setStats||setStats)([metric(plans.length,'PLANS')]);
    const rows=plans.map(p=>`<tr><td><b>${esc(p.name)}</b><small>${esc(p.description||'')}</small></td><td>${esc(govTeamNameSafe(p.teamId))}</td><td>${apimLimit(p.ratePerMinute)}</td><td>${apimLimit(p.dailyQuota)}</td><td class="prod-row-actions">${apimCanManage()?apimButton('Edit','plan-edit',p.id)+apimButton('Delete','plan-delete',p.id,'danger'):''}</td></tr>`);
    return panel('Plans','Limits per key: calls per minute and calls per UTC day. Workers enforce them per instance, so a deployment with several instances gets an equal share each. Callers over a limit get HTTP 429 with Retry-After.',
      apimTable(['Plan','Team','Calls per minute','Calls per day','Actions'],rows,'No plans. Keys without a plan have no limits.'),apimCanManage()?apimButton('New plan','plan-new','','primary'):'');
  },

  async usage(){
    const u=apim.usage;
    if(!apim.cache.consumers)try{apim.cache.consumers=await api('/api/api-management/consumers')}catch{apim.cache.consumers=[]}
    const data=await api('/api/api-management/usage'+prodQuery({hours:u.hours,consumerId:u.consumerId}));apim.cache.usage=data;const t=data.totals;
    (this.setStats||setStats)([metric(apimNumber(t.calls,0),'CALLS'),metric(t.calls?`${apimNumber((t.clientErrors+t.serverErrors)*100/t.calls,2)} %`:'—','ERROR RATE',`${t.serverErrors} server errors`),
      metric(apimNumber(t.denied,0),'REFUSED','Missing or invalid keys, retired APIs, limits'),metric(apimNumber(t.throttled,0),'THROTTLED','Over a plan limit')]);
    const peak=Math.max(1,...data.series.map(s=>s.calls));
    const chart=data.series.length?`<div class="apim-chart" role="img" aria-label="Calls per hour: ${esc(data.series.map(s=>`${fmt(s.hour)} ${s.calls}`).join(', '))}">${data.series.map(s=>`<i title="${esc(fmt(s.hour))}: ${esc(s.calls)} calls, ${esc(s.errors)} errors" style="--value:${Math.max(2,Math.round(s.calls*100/peak))}%"${s.errors?' class="errors"':''}></i>`).join('')}</div>`:'';
    const controls=`<form class="apim-filters" data-apim-usage aria-label="Usage window"><label>Window${select('hours',APIM_WINDOWS,u.hours)}</label><label>Consumer${select('consumerId',[['','All consumers'],...(apim.cache.consumers||[]).map(c=>[c.id,c.name])],u.consumerId)}</label><button type="submit">Show</button>${apimButton('Download CSV','usage-csv')}</form>`;
    const rows=data.rows.map(r=>`<tr><td><b class="apim-path">${esc(r.route)}</b><small>${esc(r.application||'')} · ${esc(r.environment||'')}</small></td><td>${esc(r.consumer)}</td><td>${apimNumber(r.calls,0)}</td><td>${r.errorRatePercent==null?'—':`${apimNumber(r.errorRatePercent,2)} %`}<small>${esc(r.clientErrors)} client · ${esc(r.serverErrors)} server</small></td><td>${apimNumber(r.denied,0)}${r.throttled?`<small>${esc(r.throttled)} throttled</small>`:''}</td><td>${r.averageMs==null?'—':`${apimNumber(r.averageMs)} ms`}<small>max ${r.maxMs==null?'—':`${apimNumber(r.maxMs)} ms`}</small></td></tr>`);
    return panel('Usage analytics','Calls, errors, refusals and latency per API and consumer as reported by the workers (every 15 seconds; agents upload on their next poll). Recorded for deployments with API keys, access rules, lifecycle settings or analytics turned on. Kept for 35 days.',
      controls+chart+apimTable(['API','Consumer','Calls','Errors','Refused','Latency'],rows,'No usage recorded in this window.'));
  },
};
function govTeamNameSafe(id){return (state.teams||[]).find(x=>x.id===id)?.name||id||'—'}

// ------------------------------------------------------------------ dialogs
function apimKeyDialog(result){
  const body=`<p class="notice success">Copy the key now. The Control Plane shows it once and stores only its hash.</p>${field('API key',`<input name="token" readonly value="${esc(result.value)}" autocomplete="off" spellcheck="false" class="gov-token apim-token">`)}<p>${apimButton('Copy key','copy-key')}</p><p class="notice">Callers send it in the <code>${esc(result.header||'X-API-Key')}</code> request header. It expires ${esc(fmt(result.key.expiresAt))}. Running workers pick it up within a few seconds (localhost) or on the agent's next poll.</p>`;
  return prodDialog('New API key',body,{wide:true});
}
function apimPlanForm(p={}){
  return field('Name',`<input name="name" required maxlength="120" value="${esc(p.name||'')}">`)+field('Description',`<input name="description" maxlength="1000" value="${esc(p.description||'')}">`)
    +field('Calls per minute',`<input name="ratePerMinute" type="number" min="0" max="1000000" value="${esc(p.ratePerMinute??'')}" placeholder="unlimited">`,'Per key. Leave empty for no limit.')
    +field('Calls per day',`<input name="dailyQuota" type="number" min="0" max="1000000000" value="${esc(p.dailyQuota??'')}" placeholder="unlimited">`,'Per key and UTC day. Leave empty for no limit.')
    +(p.id||!apimTech()?'':field('Team',select('teamId',(state.teams||[]).filter(t=>t.status==='ACTIVE').map(t=>[t.id,t.name]),'technology-team')));
}
function apimPlanPayload(form){const payload={name:formValue(form,'name'),description:formValue(form,'description'),ratePerMinute:formNumber(form,'ratePerMinute'),dailyQuota:formNumber(form,'dailyQuota')};if(form.elements.teamId)payload.teamId=formValue(form,'teamId');return payload}
function apimConsumerForm(c={}){
  return field('Name',`<input name="name" required maxlength="120" value="${esc(c.name||'')}">`)+field('Description',`<input name="description" maxlength="1000" value="${esc(c.description||'')}">`)
    +field('Contact',`<input name="contact" maxlength="200" value="${esc(c.contact||'')}" placeholder="Owner or support address">`)
    +(c.id||!apimTech()?'':field('Team',select('teamId',(state.teams||[]).filter(t=>t.status==='ACTIVE').map(t=>[t.id,t.name]),'technology-team'),'Keys of this consumer can call this team\'s APIs only.'));
}
function apimConsumerPayload(form){const payload={name:formValue(form,'name'),description:formValue(form,'description'),contact:formValue(form,'contact')};if(form.elements.teamId)payload.teamId=formValue(form,'teamId');return payload}

const APIM_ACTIONS={
  async tab(id){apim.tab=id;renderApiManagement()},
  async refresh(){await apimLoad()},
  async 'copy-key'(_id,button){const input=button.closest('form')?.querySelector('.apim-token');if(!input)return;input.select();try{await navigator.clipboard.writeText(input.value)}catch{document.execCommand('copy')}toast('Key copied')},

  async 'api-details'(id){
    const data=await api(`/api/api-management/catalog/${encodeURIComponent(id)}`);const s=data.settings;
    const endpoints=data.endpoints.map(e=>`<tr><td><b>${esc(e.dataPlaneId)}</b><small>${esc(e.namespace||'')} · ${esc(e.instances)} instance(s)</small></td><td>${status(e.state)}</td><td>${e.url?`<code>${esc(e.url)}</code>`:'set at deploy time'}${e.docsUrl?`<small>${apimLink(e.docsUrl,'Interactive docs')} · ${apimLink(e.specUrl,'OpenAPI contract')}</small>`:''}</td><td class="prod-row-actions">${apimButton('OpenAPI outline','deployment-openapi',e.deploymentId)}${apimCanManage()?apimButton('Policy file','deployment-policy',e.deploymentId):''}</td></tr>`);
    const keys=data.keys.map(k=>`<tr><td><b>${esc(k.consumer||k.consumerId)}</b><small><code>${esc(k.hint||'')}</code> ${esc(k.label||'')}</small></td><td>${esc(k.planName||'none')}</td><td>${esc(fmt(k.expiresAt))}</td></tr>`);
    const facts=[['Route',`${data.method} ${data.path}`],['Application',`${data.application} (${data.versions.join(', ')})`],['Task',data.taskName],['Environment',data.environment],['Team',data.teamName],['Protocol',data.protocol],['Listener authentication',data.authentication],['Access',s.access==='key'?'API key required (X-API-Key)':'open'],['Usage analytics',s.analytics?'on':'off'],['Lifecycle',data.lifecycle],['Sunset',s.sunsetAt?fmt(s.sunsetAt):'—'],['Description',s.description||'—']];
    const body=`<dl class="apim-facts">${facts.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}${s.link?`<dt>Deprecation notice</dt><dd>${apimLink(s.link)}</dd>`:''}${s.successor?`<dt>Successor</dt><dd>${apimLink(s.successor)}</dd>`:''}</dl><h3>Endpoints</h3>${apimTable(['Machine','State','URL','Actions'],endpoints,'No endpoints.')}<h3>Keys that may call this API</h3>${apimTable(['Consumer','Plan','Expires'],keys,'No active keys apply to this API.')}<p class="notice">The policy file lets an exported engine that runs outside a managed data plane enforce the same keys and lifecycle: set MINA_API_POLICY_FILE to its path.</p>`;
    await prodDialog(`${data.method} ${data.path}`,body,{wide:true});
  },
  async 'api-access'(id){
    const a=apimEntry(id);if(!a)return;const s=a.settings;
    const body=`<p>${apimMethod(a.method)} <b class="apim-path">${esc(a.path)}</b> · ${esc(a.environment)}</p><fieldset class="gov-fieldset"><legend>Access</legend><label class="desk-check prod-check"><input type="radio" name="access" value="open" ${s.access!=='key'?'checked':''}> Open — callers need only the listener's own authentication</label><label class="desk-check prod-check"><input type="radio" name="access" value="key" ${s.access==='key'?'checked':''}> API key required — a consumer key in the X-API-Key header, with its plan limits</label></fieldset>${checkbox('analytics','Collect usage analytics for this API',s.analytics)}${field('Description',`<input name="description" maxlength="2000" value="${esc(s.description||'')}">`,'Shown in the catalog and the OpenAPI outline.')}<p class="notice">Changes reach running workers without a restart: localhost at once, remote machines on the agent's next poll.</p>`;
    const result=await prodDialog('API access',body,{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/api-management/apis/${encodeURIComponent(id)}/settings`,{access:form.querySelector('input[name="access"]:checked')?.value||'open',analytics:formChecked(form,'analytics'),description:formValue(form,'description')},'PUT')});
    if(result)await apimAfter('Access saved');
  },
  async 'api-lifecycle'(id){
    const a=apimEntry(id);if(!a)return;const s=a.settings;const sunset=s.sunsetAt?prodLocal(new Date(s.sunsetAt)):'';
    const body=`<p>${apimMethod(a.method)} <b class="apim-path">${esc(a.path)}</b> · ${esc(a.environment)}</p>${field('State',select('state',[['active','Active'],['deprecated','Deprecated — still served, with Deprecation and Sunset headers'],['retired','Retired — answers 410 Gone']],s.state))}${field('Sunset',`<input name="sunsetAt" type="datetime-local" value="${esc(sunset)}">`,'When the API stops being served (your local time).')}${checkbox('retireAtSunset','Retire automatically at the sunset time',s.retireAtSunset)}${field('Deprecation notice URL',`<input name="link" type="url" maxlength="1000" value="${esc(s.link||'')}" placeholder="https://">`)}${field('Successor URL',`<input name="successor" type="url" maxlength="1000" value="${esc(s.successor||'')}" placeholder="https://">`,'Usually the replacing API version.')}`;
    const result=await prodDialog('API lifecycle',body,{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/api-management/apis/${encodeURIComponent(id)}/lifecycle`,{state:formValue(form,'state'),sunsetAt:prodIso(formValue(form,'sunsetAt'))||null,retireAtSunset:formChecked(form,'retireAtSunset'),link:formValue(form,'link'),successor:formValue(form,'successor')},'PUT')});
    if(result)await apimAfter('Lifecycle saved');
  },
  async 'api-openapi'(id){await prodDownload(`/api/api-management/catalog/${encodeURIComponent(id)}/openapi`,'api.openapi.json');toast('OpenAPI outline downloaded')},
  async 'deployment-openapi'(id){await prodDownload(`/api/api-management/deployments/${encodeURIComponent(id)}/openapi`,'deployment.openapi.json');toast('OpenAPI outline downloaded')},
  async 'deployment-policy'(id){await prodDownload(`/api/api-management/deployments/${encodeURIComponent(id)}/policy`,'api-policy.json');toast('Policy file downloaded')},

  async 'consumer-new'(){const result=await prodDialog('New consumer',apimConsumerForm(),{submit:'Create',onSubmit:form=>prodJson('/api/api-management/consumers',apimConsumerPayload(form))});if(result)await apimAfter('Consumer created')},
  async 'consumer-edit'(id){const c=(apim.cache.consumers||[]).find(x=>x.id===id);if(!c)return;const result=await prodDialog(`Edit ${c.name}`,apimConsumerForm(c),{submit:'Save',onSubmit:form=>prodJson(`/api/api-management/consumers/${encodeURIComponent(id)}`,apimConsumerPayload(form),'PUT')});if(result)await apimAfter('Consumer saved')},
  async 'consumer-suspend'(id){if(!confirm('Suspend this consumer? All its keys stop working until it is activated again.'))return;await api(`/api/api-management/consumers/${encodeURIComponent(id)}/suspend`,{method:'POST'});await apimAfter('Consumer suspended')},
  async 'consumer-activate'(id){await api(`/api/api-management/consumers/${encodeURIComponent(id)}/activate`,{method:'POST'});await apimAfter('Consumer activated')},
  async 'consumer-delete'(id){if(!confirm('Delete this consumer and its revoked keys?'))return;await api(`/api/api-management/consumers/${encodeURIComponent(id)}`,{method:'DELETE'});await apimAfter('Consumer deleted')},
  async 'key-new'(id){
    const c=(apim.cache.consumers||[]).find(x=>x.id===id);if(!c)return;
    if(!apim.cache.catalog)try{await apimCatalog()}catch{}
    const plans=(apim.cache.plans||[]).filter(p=>p.teamId===c.teamId).map(p=>[p.id,`${p.name} (${apimLimit(p.ratePerMinute)}/min, ${apimLimit(p.dailyQuota)}/day)`]);
    const apis=apimTeamApis(c.teamId);const environments=[...new Set(apis.map(a=>a.environment))].sort();
    const body=`<p>Consumer <b>${esc(c.name)}</b></p>${field('Plan',select('planId',[['','No plan (no limits)'],...plans],plans[0]?.[0]||''))}${field('Label',`<input name="label" maxlength="120" placeholder="e.g. production integration">`)}<fieldset class="gov-fieldset"><legend>Environments</legend>${environments.length?checklist('environments',environments.map(e=>[e,e]),[]):'<div class="empty">No environments with APIs yet.</div>'}<small>None selected: every environment.</small></fieldset><fieldset class="gov-fieldset"><legend>APIs</legend>${apis.length?checklist('apiIds',apis.map(a=>[a.id,`${a.method} ${a.path} · ${a.environment} · ${a.application}`]),[]):'<div class="empty">This team has no APIs yet.</div>'}<small>None selected: every API of the team.</small></fieldset>${field('Expires in (days)','<input name="expiresInDays" type="number" min="1" max="3650" value="365" required>')}`;
    const result=await prodDialog('Issue API key',body,{submit:'Issue key',wide:true,onSubmit:form=>prodJson(`/api/api-management/consumers/${encodeURIComponent(id)}/keys`,{planId:formValue(form,'planId')||null,label:formValue(form,'label'),environments:formList(form,'environments'),apiIds:formList(form,'apiIds'),expiresInDays:formNumber(form,'expiresInDays')||365})});
    if(result){await apimKeyDialog(result);await apimAfter('Key issued')}
  },
  async 'key-revoke'(id){if(!confirm('Revoke this key? Calls with it are refused as soon as the workers receive the change.'))return;await api(`/api/api-management/keys/${encodeURIComponent(id)}/revoke`,{method:'POST'});await apimAfter('Key revoked')},
  async 'key-delete'(id){if(!confirm('Delete this revoked key record?'))return;await api(`/api/api-management/keys/${encodeURIComponent(id)}`,{method:'DELETE'});await apimAfter('Key deleted')},

  async 'plan-new'(){const result=await prodDialog('New plan',apimPlanForm(),{submit:'Create',onSubmit:form=>prodJson('/api/api-management/plans',apimPlanPayload(form))});if(result)await apimAfter('Plan created')},
  async 'plan-edit'(id){const p=(apim.cache.plans||[]).find(x=>x.id===id);if(!p)return;const result=await prodDialog(`Edit ${p.name}`,apimPlanForm(p),{submit:'Save',onSubmit:form=>prodJson(`/api/api-management/plans/${encodeURIComponent(id)}`,apimPlanPayload(form),'PUT')});if(result)await apimAfter('Plan saved')},
  async 'plan-delete'(id){if(!confirm('Delete this plan?'))return;await api(`/api/api-management/plans/${encodeURIComponent(id)}`,{method:'DELETE'});await apimAfter('Plan deleted')},

  async 'usage-csv'(){await prodDownload('/api/api-management/usage.csv'+prodQuery({hours:apim.usage.hours,consumerId:apim.usage.consumerId}),'api-usage.csv');toast('Usage exported')},
};

document.addEventListener('click',event=>{
  const button=event.target.closest?.('[data-apim]');if(!button||button.disabled)return;
  const handler=APIM_ACTIONS[button.dataset.apim];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-apim-filter]')){event.preventDefault();apim.filters={q:formValue(form,'q'),environment:formValue(form,'environment'),lifecycle:formValue(form,'lifecycle')};apimLoad()}
  else if(form?.matches?.('[data-apim-usage]')){event.preventDefault();apim.usage={hours:Number(formValue(form,'hours'))||24,consumerId:formValue(form,'consumerId')};apimLoad()}
});

pageMeta.apiManagement=['GOVERN','API management','Catalog of the APIs your deployments expose, consumer keys and plans, deprecation and usage analytics.'];
const previousApiManagementRender=render;
render=function(){return state.view==='apiManagement'?renderApiManagement():previousApiManagementRender()};
