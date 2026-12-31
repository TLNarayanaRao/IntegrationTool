// Visual operator-console views. They only render values reported by the
// Control Plane and its agents; unavailable telemetry stays explicitly blank.
const bytes=value=>value==null?'—':`${(Number(value)/1024/1024/1024).toFixed(1)} GB`,pct=value=>value==null?0:Math.max(0,Math.min(100,Number(value)));
function gauge(label,value,detail,tone='cyan'){const amount=pct(value);return `<article class="telemetry-gauge ${tone}" style="--value:${amount}%"><div><b>${value==null?'—':`${amount.toFixed(amount%1?1:0)}%`}</b><small>${esc(label)}</small></div><span>${esc(detail||'Awaiting agent telemetry')}</span></article>`}
function executionRows(values,empty){return values?.length?values.map(x=>{const total=Number(x.total||0),failed=Number(x.failed||0),rate=total?Math.round((total-failed)*100/total):100;return `<div class="execution-row"><div><b>${esc(x.name)}</b><small>${esc(total)} completed or failed events</small></div><div class="progress"><i style="--value:${Number.isFinite(rate)?rate:0}%"></i></div><span>${esc(x.completed||0)} ok</span><span class="${failed?'fault':''}">${failed||0} failed</span></div>`}).join(''):`<div class="empty">${esc(empty)}</div>`}
const baseLoad=load;load=async function(){await baseLoad();try{state.operatorMetrics=await api('/api/operator/metrics');if(state.view==='observability')renderObservability()}catch(error){console.warn('Operator metrics unavailable',error)}};
const state={view:'home',health:{},session:{},overview:{},dataPlanes:[],capabilities:[],applications:[],deployments:[],resources:[],teams:[],principals:[],observability:{},audit:[],assetTeam:'technology-team',operatorMetrics:{}};
const q=s=>document.querySelector(s),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),fmt=v=>v?new Date(v).toLocaleString():'—',jsArg=v=>esc(JSON.stringify(String(v??'')));
let controlPlaneKey=localStorage.getItem('mina-control-plane-key')||'';
// Native HTML dialogs work in browsers AND the optional Windows desktop client.
function askControlPlaneValue(label, initial='', secret=false) {
  return new Promise(resolve => {
    const modal=document.createElement('dialog'), form=document.createElement('form');
    const title=document.createElement('label'), input=document.createElement('input');
    const actions=document.createElement('div'), cancel=document.createElement('button'), submit=document.createElement('button');
    title.textContent=label; input.type=secret?'password':'text'; input.value=initial; input.autocomplete=secret?'off':'on';
    title.append(input); cancel.textContent='Cancel'; cancel.type='button'; submit.textContent=secret?'Sign in':'Save'; submit.type='submit';
    actions.className='modal-actions'; actions.append(cancel,submit); form.append(title,actions); modal.append(form); document.body.append(modal);
    let result=null;
    cancel.addEventListener('click',()=>modal.close());
    form.addEventListener('submit',event=>{event.preventDefault();result=input.value;modal.close();});
    modal.addEventListener('close',()=>{input.value='';modal.remove();resolve(result);},{once:true});
    modal.showModal(); input.focus();
  });
}
let credentialDialog;
// Sign-in: directory (LDAP realm) username and password, or an access key.
// Resolves with the credential to send (a mina-sess_ session token or the key).
function askControlPlaneCredential(){
  if(!credentialDialog)credentialDialog=showSignInDialog().finally(()=>{credentialDialog=null;});
  return credentialDialog;
}
async function showSignInDialog(){
  let realms=[];
  try{const response=await fetch('/api/auth/realms');if(response.ok)realms=await response.json()}catch{}
  return new Promise(resolve=>{
    const modal=document.createElement('dialog');modal.className='prod-dialog sign-in-dialog';modal.setAttribute('aria-labelledby','signInTitle');
    const directory=realms.length>0;
    modal.innerHTML=`<form class="prod-form"><div class="modal-title"><div><h2 id="signInTitle">Sign in to MINA Control Plane</h2><small>${realms.some(realm=>realm.id==='mina-admin')?'Admin: choose MINA Admin. Team members: choose your directory':directory?'Use your directory account, or an access key':'Enter an owner key, delivery-team key or service-account token'}</small></div><button type="button" class="icon" data-cancel aria-label="Close sign-in">×</button></div>
      <div class="prod-body">
        <div data-mode="directory" ${directory?'':'hidden'}>
          <label class="prod-field">Realm<select name="realm">${realms.map(realm=>`<option value="${esc(realm.id)}">${esc(realm.name)}</option>`).join('')}</select></label>
          <label class="prod-field">Username<input name="username" autocomplete="username" spellcheck="false"></label>
          <label class="prod-field">Password<input name="password" type="password" autocomplete="current-password"></label>
        </div>
        <div data-mode="key" ${directory?'hidden':''}><label class="prod-field">Access key<input name="key" type="password" autocomplete="off" spellcheck="false"></label></div>
        ${directory?'<button type="button" class="link-button" data-switch>Use an access key instead</button>':''}
      </div><p class="prod-error" role="alert" hidden></p>
      <div class="modal-actions prod-actions"><button type="button" data-cancel>Cancel</button><button class="primary" type="submit">Sign in</button></div></form>`;
    document.body.append(modal);
    const form=modal.querySelector('form'),error=modal.querySelector('.prod-error');let mode=directory?'directory':'key',result=null;
    const show=()=>{modal.querySelectorAll('[data-mode]').forEach(section=>section.hidden=section.dataset.mode!==mode);const toggle=modal.querySelector('[data-switch]');if(toggle)toggle.textContent=mode==='directory'?'Use an access key instead':'Sign in with a username and password';(form.elements[mode==='directory'?'username':'key'])?.focus()};
    modal.querySelector('[data-switch]')?.addEventListener('click',()=>{mode=mode==='directory'?'key':'directory';error.hidden=true;show()});
    modal.querySelectorAll('[data-cancel]').forEach(button=>button.addEventListener('click',()=>modal.close()));
    form.addEventListener('submit',async event=>{
      event.preventDefault();error.hidden=true;
      if(mode==='key'){const key=form.elements.key.value.trim();if(!key){error.textContent='Enter an access key';error.hidden=false;return}result=key;modal.close();return}
      const button=form.querySelector('[type=submit]');button.disabled=true;
      try{
        const response=await request('/api/auth/login',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({realm:form.elements.realm.value,username:form.elements.username.value.trim(),password:form.elements.password.value})});
        if(!response.ok)throw Error(await responseErrorText(response,'Sign-in failed'));
        result=(await response.json()).token;modal.close();
      }catch(failure){error.textContent=failure.message;error.hidden=false;form.elements.password.value='';form.elements.password.focus()}
      finally{button.disabled=false}
    });
    modal.addEventListener('close',()=>{form.reset();modal.remove();resolve(result)},{once:true});
    modal.showModal();show();
  });
}
// A browser only says "Failed to fetch" when no answer arrives. Every request goes through here,
// so that the operator reads what happened, and the page continues by itself when the server is back.
function connectionText(method='GET'){
  const cause=globalThis.navigator?.onLine===false?'This computer has no network connection.':`The Control Plane${globalThis.location?.host?` at ${location.host}`:''} is not answering. It may be stopped or restarting, or the network or VPN is disconnected.`;
  return `${cause} ${/^(GET|HEAD)$/i.test(method)?'This page reconnects by itself.':'The action may already have been carried out: check that before you repeat it.'}`;
}
let reconnectTimer=null;
function connectionLost(){
  const pill=q('#health');if(pill){pill.textContent='NOT CONNECTED';pill.classList.add('offline')}
  if(!reconnectTimer)reconnectTimer=setTimeout(reconnect,3000);
}
async function reconnect(){
  let response=null;
  try{response=await fetch('/api/health',{cache:'no-store'})}catch{}
  if(!response?.ok){reconnectTimer=setTimeout(reconnect,3000);return}
  reconnectTimer=null;
  toast('Connected to the Control Plane again');
  const pill=q('#health');if(pill){pill.textContent='ONLINE';pill.classList.remove('offline')}
  // Do not replace a page while somebody fills in a form on it.
  if(!document.querySelector('dialog[open]')&&!(typeof prodFilterEdited==='function'&&prodFilterEdited()))load();
}
async function request(url,options={}){
  try{return await fetch(url,options)}
  catch(error){
    if(error?.name==='AbortError')throw error;
    connectionLost();
    const failure=Error(connectionText(options.method));failure.unreachable=true;throw failure;
  }
}
// For an answer without a reason of its own, such as the page of a proxy.
function httpErrorText(response){
  const code=`HTTP ${response.status}${response.statusText?` ${response.statusText}`:''}`;
  if([502,503,504].includes(response.status))return `The Control Plane is not available behind its gateway (${code}). It may be stopped or restarting.`;
  if(response.status>=500)return `The Control Plane had an internal error (${code}). Its log shows the cause.`;
  return response.statusText||code;
}
// Another tab signed in again while this one still used the old credential: go on with the new one instead of
// asking twice. Only for reading: an action is never sent under a sign-in this page has not shown yet.
function newerSignIn(used,method='GET'){
  const stored=localStorage.getItem('mina-control-plane-key')||'';
  if(!stored||stored===used||String(method).toUpperCase()!=='GET')return false;
  controlPlaneKey=stored;return true;
}
async function api(url,options={},retry=true){const used=controlPlaneKey,headers={...(options.headers||{})};if(controlPlaneKey)headers['X-Admin-Key']=controlPlaneKey;if(state.activeTeam&&!headers['X-Mina-Team'])headers['X-Mina-Team']=state.activeTeam;const response=await request(url,{...options,headers});if(response.status===401&&retry){if(newerSignIn(used,options.method)){setTimeout(()=>load());return api(url,options)}const entered=await askControlPlaneCredential();if(entered){controlPlaneKey=entered.trim();localStorage.setItem('mina-control-plane-key',controlPlaneKey);return api(url,options,false)}if((localStorage.getItem('mina-control-plane-key')||'')===used)localStorage.removeItem('mina-control-plane-key');controlPlaneKey=''}if(!response.ok){let message=httpErrorText(response);try{message=apiErrorText((await response.json())?.detail,message)}catch{}const error=Error(message);error.status=response.status;throw error}if(response.status===204)return null;try{return await response.json()}catch{throw Error('The answer of the Control Plane was incomplete or not JSON. Try again; if it stays, check the proxy or gateway in front of it.')}}
// FastAPI returns {detail: string | validation-error[] | object}; never surface "[object Object]".
function apiErrorText(detail,fallback='Request failed'){if(detail==null||detail==='')return fallback;if(typeof detail==='string')return detail;if(Array.isArray(detail))return detail.map(item=>item&&typeof item==='object'?[Array.isArray(item.loc)?item.loc.filter(part=>part!=='body').join('.'):'',item.msg||item.message||JSON.stringify(item)].filter(Boolean).join(': '):String(item)).join('; ')||fallback;if(typeof detail==='object')return String(detail.message||detail.msg||detail.error||JSON.stringify(detail));return String(detail)}
async function responseErrorText(response,fallback){try{return apiErrorText((await response.json())?.detail,fallback)}catch{return fallback}}
// Client-side "show more" cap so large estates (hundreds of rows) stay responsive.
const listLimits={};
function limitedRows(key,items,size=100){const list=items||[],shown=Math.min(list.length,listLimits[key]||size);return {rows:list.slice(0,shown),more:list.length>shown?`<div class="list-more"><span>Showing ${shown} of ${list.length}</span><button type="button" data-show-more="${esc(key)}" data-show-size="${size}">Show ${Math.min(size,list.length-shown)} more</button></div>`:''}}
document.addEventListener('click',event=>{const button=event.target.closest?.('[data-show-more]');if(!button)return;listLimits[button.dataset.showMore]=(listLimits[button.dataset.showMore]||Number(button.dataset.showSize)||100)+(Number(button.dataset.showSize)||100);render()});
// Excel reads a CSV file as UTF-8 only when it starts with a byte order mark; without it emojis and
// accents are garbled. The API answers stay without the mark, so scripts that read them do not change.
const CSV_MARK=new Uint8Array([0xEF,0xBB,0xBF]);
async function spreadsheetBlob(blob,name=''){
  if(!/text\/csv/i.test(blob.type||'')&&!/\.csv$/i.test(name))return blob;
  const start=new Uint8Array(await blob.slice(0,3).arrayBuffer());
  return CSV_MARK.every((byte,index)=>start[index]===byte)?blob:new Blob([CSV_MARK,blob],{type:'text/csv;charset=utf-8'});
}
function toast(message,error=false){const el=q('#toast');el.textContent=message;el.className=error?'error':'';el.style.display='block';toastOnTop(el,true);clearTimeout(el.timer);el.timer=setTimeout(()=>{el.style.display='none';toastOnTop(el,false)},error?8000:4200)}
// An open dialog covers everything on the page, also a message with a high z-index: a refused save in a dialog looked like
// nothing had happened. As a popover the message is shown above the dialog.
function toastOnTop(el,shown){if(!el.showPopover)return;try{el.popover='manual';if(el.matches(':popover-open'))el.hidePopover();if(shown)el.showPopover()}catch{/* The message stays on the page. */}}
function status(value){const text=String(value||'UNKNOWN'),token=text.toLowerCase().replace(/ +/g,'-');return `<span class="state ${/^[a-z][a-z0-9_-]{0,31}$/.test(token)?token:'unknown'}">${esc(text)}</span>`}
function panel(title,subtitle,body,action=''){return `<section class="panel"><div class="panel-title"><div><h2>${esc(title)}</h2><small>${esc(subtitle)}</small></div>${action}</div>${body}</section>`}
function metric(value,label,detail=''){return `<article><b>${esc(value)}</b><small>${esc(label)}</small>${detail?`<em>${esc(detail)}</em>`:''}</article>`}
function setStats(values){q('#stats').innerHTML=values.join('')}
function action(label,handler){q('#pageActions').innerHTML=`<button class="primary" id="pageAction">${esc(label)}</button>`;q('#pageAction').onclick=handler}
function versionLabel(version){const value=String(version||'');return /^\d/.test(value)?`v${value}`:value?`${value} build`:'version unknown'}
function noAction(){q('#pageActions').innerHTML=''}
function tags(values=[]){return `<div class="tags">${values.map(value=>`<em>${esc(value)}</em>`).join('')}</div>`}
function planeName(id){return state.dataPlanes.find(x=>x.id===id)?.name||id||'—'}
function teamName(id){return state.teams.find(x=>x.id===id)?.name||id||'—'}

function renderHome(){const o=state.overview,dp=o.dataPlanes||{},cap=o.capabilities||{},apps=o.applications||{};setStats([metric(`${dp.running||0}/${dp.total||0}`,'DATA PLANES RUNNING',`${dp.warning||0} warning · ${dp.critical||0} critical`),metric(`${cap.running||0}/${cap.total||0}`,'CAPABILITIES HEALTHY'),metric(apps.deployments||0,'APPLICATION DEPLOYMENTS',`${apps.runningInstances||0} running instances`),metric(state.observability.summary?.requestCount||0,'CONTROL PLANE REQUESTS',`${state.observability.summary?.errorRate||0}% error rate`)]);noAction();const planeRows=state.dataPlanes.map(x=>`<div class="asset-row"><div><b>${esc(x.name)}</b><small>${esc(x.type)} · ${esc(x.region)}</small></div>${status(x.status)}<span>${x.capabilityCount||0} capabilities</span><span>${x.applicationCount||0} applications</span><time>${fmt(x.lastHeartbeat)}</time></div>`).join('')||'<div class="empty">No data planes registered.</div>';const activity=(o.recentActivity||[]).map(x=>`<div class="timeline"><i></i><div><b>${esc(x.action)}</b><span>${esc(x.target)}</span><small>${esc(x.detail)}</small></div><time>${fmt(x.time)}</time></div>`).join('')||'<div class="empty">No recent activity.</div>';q('#content').innerHTML=panel('Data-plane status','Health reported through registered management tunnels',`<div class="asset-list">${planeRows}</div>`)+panel('Recent control-plane activity','Latest provisioning, deployment, and governance operations',`<div class="timeline-list">${activity}</div>`)}
function renderApplications(){const packages=state.applications.length,running=state.deployments.filter(x=>x.state==='RUNNING').length,failed=state.deployments.filter(x=>x.state==='FAILED').length;setStats([metric(packages,'PACKAGES'),metric(state.deployments.filter(x=>x.state!=='UNDEPLOYED').length,'DEPLOYMENTS'),metric(running,'RUNNING'),metric(failed,'FAILED')]);q('#pageActions').innerHTML=`<input id="applicationSearch" type="search" placeholder="Search applications, packages, environments…"><select id="assetTeamPicker" title="Team ownership">${state.teams.filter(x=>x.status==='ACTIVE').map(x=>`<option value="${esc(x.id)}" ${x.id===state.assetTeam?'selected':''}>${esc(x.name)}</option>`).join('')}</select><button class="primary" id="pageAction">Upload package</button>`;q('#assetTeamPicker').onchange=e=>state.assetTeam=e.target.value;q('#pageAction').onclick=()=>q('#packageFile').click();const deployments=state.deployments.filter(x=>x.state!=='UNDEPLOYED').map(x=>`<div class="app-row searchable" data-search="${esc(`${x.application} ${x.packageId} ${x.environment} ${x.state} ${planeName(x.dataPlaneId||x.machine)}`.toLowerCase())}"><div><b>${esc(x.application)}</b><small>${esc(x.packageId)} · ${esc(x.environment)} · ${esc(teamName(x.teamId))}</small></div><span>${esc(planeName(x.dataPlaneId||x.machine))}<small>${esc(x.namespace||'default')}</small></span><span>${status(x.state)} ${status(x.health?.status||'PENDING')}</span><b>${(x.instances||[]).length}/${x.desiredInstances}</b><div class="actions"><button onclick="details(${jsArg(x.id)})">Manage</button>${x.state==='RUNNING'?`<button onclick="lifecycle(${jsArg(x.id)},'stop')">Stop</button>`:`<button onclick="lifecycle(${jsArg(x.id)},'start')">Start</button>`}<button class="danger" onclick="lifecycle(${jsArg(x.id)},'undeploy')">Undeploy</button></div></div>`).join('')||'<div class="empty">No application deployments.</div>';const packagesHtml=state.applications.map(x=>`<div class="package searchable" data-search="${esc(`${x.applicationName} ${x.packageId} ${x.target} ${(x.environments||[]).join(' ')}`.toLowerCase())}"><div><b>${esc(x.applicationName)}</b><small>${esc(x.packageId)} · ${esc(x.target)} · ${x.fileCount||0} files · ${esc(teamName(x.teamId))}</small></div>${status(x.status)}<span>${(x.environments||[]).map(e=>`<em>${esc(e)}</em>`).join('')}</span><div class="actions"><button onclick="packageDetails(${jsArg(x.packageId)},${jsArg(x.teamId)})">Archive</button><button onclick="openDeploy(${jsArg(x.packageId)},${jsArg(x.teamId)})">Deploy</button><button class="danger" onclick="deletePackage(${jsArg(x.packageId)},${jsArg(x.teamId)})">Delete</button></div></div>`).join('')||'<div class="empty">Upload a MINA deployment package.</div>';q('#content').innerHTML=panel('Application deployments','Search, health, lifecycle, configuration, Starter Tasks, and revision history',`<div class="app-list">${deployments}</div>`)+panel('Team-isolated application package repository','Inspect archive tasks, deploy, review profiles, revisions, or delete unused packages',`<div class="package-list">${packagesHtml}</div>`);q('#applicationSearch').oninput=e=>document.querySelectorAll('#content .searchable').forEach(row=>row.hidden=!row.dataset.search.includes(e.target.value.trim().toLowerCase()))}
function renderEnvironments(){setStats([metric(state.applications.reduce((n,x)=>n+(x.environments||[]).length,0),'PROFILES'),metric(state.applications.reduce((n,x)=>n+Object.values(x.secretKeysByEnvironment||{}).flat().length,0),'SECRET REQUIREMENTS'),metric(state.deployments.length,'DEPLOYMENT SCOPES'),metric('ENCRYPTED','SECRET STORAGE')]);noAction();const page=limitedRows('environments',state.applications);q('#content').innerHTML=panel('Environment profiles and secret requirements','Export for review, edit or upload a non-secret profile, and optionally redeploy running applications',`<div class="cards">${page.rows.map(pkg=>`<article class="card"><div class="card-head"><div><b>${esc(pkg.applicationName)}</b><small>${esc(pkg.packageId)}</small></div></div>${(pkg.environments||[]).map(env=>`<div class="environment profile-row"><b>${esc(env)}</b><span>${((pkg.secretKeysByEnvironment||{})[env]||[]).length} required secret${((pkg.secretKeysByEnvironment||{})[env]||[]).length===1?'':'s'}</span>${tags((pkg.secretKeysByEnvironment||{})[env]||[])}<div class="actions"><button onclick="exportProfile(${jsArg(pkg.packageId)},${jsArg(pkg.teamId)},${jsArg(env)})">Export</button><button onclick="editProfile(${jsArg(pkg.packageId)},${jsArg(pkg.teamId)},${jsArg(env)})">Edit / upload</button></div></div>`).join('')}</article>`).join('')||'<div class="empty">Environment profiles appear after package upload.</div>'}</div>${page.more}`)}
function renderObservability(){const o=state.observability,s=o.summary||{};setStats([metric(s.requestCount||0,'REQUEST COUNT'),metric(`${s.errorRate||0}%`,'ERROR RATE'),metric(s.runningInstances||0,'RUNNING INSTANCES'),metric(s.applications||0,'APPLICATIONS')]);noAction();const planes=(o.dataPlanes||[]).map(x=>`<div class="telemetry-row"><div><b>${esc(x.name)}</b><small>${esc(x.id)}</small></div>${status(x.status)}<span>CPU ${x.cpuPercent==null?'—':esc(x.cpuPercent)+'%'}</span><span>MEM ${x.memoryPercent==null?'—':esc(x.memoryPercent)+'%'}</span><time>${fmt(x.lastHeartbeat)}</time></div>`).join('');const routes=Object.entries(o.requests?.routes||{}).sort((a,b)=>b[1]-a[1]).slice(0,12).map(([name,count])=>`<div class="bar"><span>${esc(name)}</span><i style="--value:${Math.min(100,Number(count))}%"></i><b>${count}</b></div>`).join('');q('#content').innerHTML=panel('Data-plane observability','Health, tunnel connectivity, CPU, and memory reported by runtime agents',`<div class="telemetry">${planes||'<div class="empty">No data-plane telemetry.</div>'}</div>`)+panel('Control-plane request activity','Top API routes since process startup',`<div class="bars">${routes||'<div class="empty">No request telemetry.</div>'}</div>`)}
function renderResources(){setStats([metric(state.resources.length,'CONFIGURED'),metric(state.resources.filter(x=>x.scope==='global').length,'GLOBAL'),metric(state.resources.filter(x=>x.type==='observability').length,'OBSERVABILITY'),metric(state.resources.filter(x=>x.type==='ingress').length,'INGRESS')]);action('Configure resource',openResource);const page=limitedRows('resources',state.resources);q('#content').innerHTML=panel('Platform resources','Global and data-plane scoped observability, ingress, storage, identity, and secret providers',`<div class="cards">${page.rows.map(x=>`<article class="card"><div class="card-head"><div><small>${esc(x.type).toUpperCase()}</small><b>${esc(x.name)}</b></div>${status(x.state)}</div><dl><dt>Scope</dt><dd>${esc(x.scope)}</dd><dt>Data plane</dt><dd>${esc(x.dataPlaneId==='*'?'All data planes':planeName(x.dataPlaneId))}</dd><dt>Updated</dt><dd>${fmt(x.updatedAt)}</dd></dl>${tags(x.tags)}</article>`).join('')||'<div class="empty">No resources configured.</div>'}</div>${page.more}`)}
function renderAudit(){setStats([metric(state.audit.length,'RECENT EVENTS'),metric(state.audit.filter(x=>x.outcome==='success').length,'SUCCESS'),metric(state.audit.filter(x=>x.outcome==='failure').length,'FAILURE'),metric(new Set(state.audit.map(x=>x.action)).size,'ACTION TYPES')]);noAction();const page=limitedRows('audit',state.audit);q('#content').innerHTML=panel('Audit trail','Operational record for package, data-plane, capability, application, resource, secret, and access changes',`<div class="audit">${page.rows.map(x=>`<div><time>${fmt(x.time)}</time>${status(String(x.outcome||'unknown').toUpperCase())}<b>${esc(x.action)}</b><span>${esc(x.target)}</span><small>${esc(typeof x.detail==='object'&&x.detail?JSON.stringify(x.detail):x.detail)}</small></div>`).join('')||'<div class="empty">No audit activity.</div>'}</div>${page.more}`)}
function render(){({home:renderHome,dataPlanes:renderDataPlanes,capabilities:renderCapabilities,applications:renderApplications,environments:renderEnvironments,observability:renderObservability,resources:renderResources,teams:renderTeams,access:renderAccess,audit:renderAudit}[state.view])()}
const pageMeta={home:['CONTROL PLANE','Platform overview','Manage every MINA data plane, capability, team, and application.'],dataPlanes:['INFRASTRUCTURE','Machines & data planes','Register, inspect, and operate remote runtime machines and their namespaces.'],capabilities:['PLATFORM SERVICES','Capabilities','Provision Integration Runtime capabilities into data-plane namespaces.'],applications:['APPLICATIONS','Application lifecycle','Deploy, scale, stop, restart, and inspect team-owned applications.'],environments:['CONFIGURATION','Environments & secrets','Review team-isolated profile configuration and encrypted secret requirements.'],observability:['OBSERVE','Runtime telemetry','Monitor live CPU, RAM, disk, execution outcomes, and Control Plane requests.'],resources:['INFRASTRUCTURE','Platform resources','Configure global or data-plane observability, ingress, storage, and identity resources.'],teams:['GOVERN','Delivery teams','Provision exclusive namespaces and team-scoped application credentials.'],access:['GOVERN','Access control','Bind users and identity-provider groups to Technology or delivery teams.'],audit:['GOVERN','Audit trail','Trace every control-plane change and lifecycle operation.']};
q('#nav').onclick=e=>{const button=e.target.closest('[data-view]');if(!button)return;if(state.view!==button.dataset.view)for(const key in listLimits)delete listLimits[key];state.view=button.dataset.view;q('#nav .active')?.classList.remove('active');button.classList.add('active');button.scrollIntoView?.({block:'nearest',inline:'nearest'});const meta=pageMeta[state.view];q('#eyebrow').textContent=meta[0];q('#pageTitle').textContent=meta[1];q('#pageDescription').textContent=meta[2];render()};
function populatePlaneSelect(select,includeGlobal=false){select.innerHTML=(includeGlobal?'<option value="*">All data planes</option>':'')+state.dataPlanes.map(x=>`<option value="${esc(x.id)}">${esc(x.name)} · ${esc(x.status)}</option>`).join('')}
function namespaces(planeId){return state.dataPlanes.find(x=>x.id===planeId)?.namespaces||['default']}
function openCapability(){populatePlaneSelect(q('#capabilityPlane'));const refresh=()=>q('#capabilityNamespace').innerHTML=namespaces(q('#capabilityPlane').value).map(x=>`<option>${esc(x)}</option>`).join('');q('#capabilityPlane').onchange=refresh;refresh();q('#capabilityDialog').showModal()}
function openResource(){populatePlaneSelect(q('#resourcePlane'),true);q('#resourceScope').onchange=()=>{q('#resourcePlane').value=q('#resourceScope').value==='global'?'*':state.dataPlanes[0]?.id||'*'};q('#resourceDialog').showModal()}
function openTeam(team) {
  const dialog=q('#teamDialog'), form=q('#teamForm');
  form.reset();
  form.dataset.edit=team?.id || '';
  q('#teamId').value=team?.id || '';
  q('#teamId').readOnly=Boolean(team);
  q('#teamName').value=team?.name || '';
  q('#teamDescription').value=team?.description || '';
  q('#teamGenerateKey').closest('label').hidden=Boolean(team);
  q('#teamKeyRole').closest('label').hidden=Boolean(team);
  q('#teamKeyRole').disabled=false;
  dialog.querySelector('h2').textContent=team?'Edit delivery team':'Provision delivery team';
  form.querySelector('button.primary').textContent=team?'Save assignments':'Provision team';
  q('#teamScopes').innerHTML=state.dataPlanes.flatMap(plane=>(plane.namespaces||[]).map(namespace=>{
    const assigned=(team?.namespaceScopes || []).some(scope=>scope.dataPlaneId===plane.id&&scope.namespace===namespace);
    const occupied=state.teams.some(other=>other.id!==team?.id&&other.kind==='delivery'&&other.status==='ACTIVE'&&
      (other.namespaceScopes||[]).some(scope=>scope.dataPlaneId===plane.id&&scope.namespace===namespace));
    return `<label><input type="checkbox" data-plane="${esc(plane.id)}" data-namespace="${esc(namespace)}" ${assigned?'checked':''} ${occupied?'disabled':''}><span><b>${esc(namespace)}</b><small>${esc(plane.name)}${occupied?' · Assigned to another team':''}</small></span></label>`;
  })).join('');
  dialog.showModal();
}
function openPrincipal(){populatePlaneSelect(q('#principalResource'),true);q('#principalTeam').innerHTML=state.teams.filter(x=>x.status==='ACTIVE').map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');q('#principalDialog').showModal()}
let deploymentFormVersion = 0;
let checkedLookupSource = null;
function invalidateDeploymentCheck() {
  deploymentFormVersion++;
  checkedLookupSource = null;
  q('#deployPreflight').hidden = true;
  q('#deployPreflight').replaceChildren();
}
function openDeploy(packageId, teamId) {
  const pkg=state.applications.find(item=>item.packageId===packageId && item.teamId===teamId);
  if(!pkg) return;
  invalidateDeploymentCheck();
  q('#deployLookupSource').value='';
  q('#deployPackageId').value=packageId;
  q('#deployTeamId').value=teamId;
  q('#deployPackage').textContent=`${pkg.applicationName} · ${packageId} · ${teamName(teamId)}`;
  q('#deployEnvironment').innerHTML=(pkg.environments || (pkg.environment?[pkg.environment]:[])).map(value=>`<option>${esc(value)}</option>`).join('');
  const scopes=state.teams.find(item=>item.id===teamId)?.namespaceScopes || [];
  const allowedNamespaces=plane=>namespaces(plane).filter(namespace=>
    state.capabilities.some(capability=>capability.dataPlaneId===plane && capability.namespace===namespace && capability.type==='integration-runtime') &&
    (teamId==='technology-team' || scopes.some(scope=>[plane,'*'].includes(scope.dataPlaneId) && [namespace,'*'].includes(scope.namespace))));
  const machineSelect=q('#deployDataPlane');
  const refreshCapabilities=()=>{
    const plane=q('#deployDataPlane').value, namespace=q('#deployNamespace').value;
    const lookup=q('#deployLookupSource');
    const options=state.deployments.filter(d=>pkg.applicationId && d.applicationId===pkg.applicationId &&
      d.teamId===teamId && d.target===pkg.target && d.environment===q('#deployEnvironment').value &&
      (d.namespace||'default')===namespace);
    const selected=lookup.value;
    lookup.innerHTML='<option value="">Automatic · carry forward on version change</option>'+
      '<option value="none">Start with packaged values only</option>'+
      options.map(d=>`<option value="${esc(d.id)}">Copy from ${esc(d.application)} · ${esc(d.packageId)} · ${esc(d.state)}</option>`).join('');
    if (selected==='none'||options.some(d=>d.id===selected)) lookup.value=selected;
    q('#deployCapability').innerHTML=state.capabilities.filter(item=>item.dataPlaneId===plane && item.namespace===namespace && item.type==='integration-runtime')
      .map(item=>`<option value="${esc(item.id)}">${esc(item.name)} · ${esc(item.version)}</option>`).join('');
  };
  const refreshNamespaces=()=>{
    const plane=q('#deployDataPlane').value;
    q('#deployNamespace').innerHTML=(plane?allowedNamespaces(plane):[]).map(value=>`<option>${esc(value)}</option>`).join('');
    refreshCapabilities();
  };
  const refreshMachines=()=>{
    const previous=machineSelect.value;
    const environment=q('#deployEnvironment').value;
    const requested=Number(q('#deployInstances').value) || 1;
    const available=state.dataPlanes.filter(item=>allowedNamespaces(item.id).length &&
      (!item.environments?.length || item.environments.includes(environment)) && (pkg.target!=='cloud' || item.type==='kubernetes'));
    const resources=item=>item.resources || item.telemetry?.system || item;
    const score=item=>Number(item.status==='ONLINE')*1000 + Math.min(100,item.freeSlots ?? 0) -
      (resources(item).cpuPercent ?? 50)/5 - (resources(item).memoryPercent ?? 50)/5;
    available.sort((left,right)=>score(right)-score(left));
    machineSelect.innerHTML=available.map(item=>{
      const system=resources(item);
      const label=[item.name,item.status,item.freeSlots==null?'':`${item.freeSlots} slots free`,
        system.cpuPercent==null?'':`CPU ${esc(system.cpuPercent)}%`,system.memoryPercent==null?'':`RAM ${esc(system.memoryPercent)}%`].filter(Boolean).join(' · ');
      return `<option value="${esc(item.id)}" ${item.acceptDeployments===false || (item.freeSlots!=null && item.freeSlots<requested)?'disabled':''}>${esc(label)}</option>`;
    }).join('') || '<option value="">No machine assigned to this environment</option>';
    if([...machineSelect.options].some(option=>option.value===previous&&!option.disabled)) machineSelect.value=previous;
    refreshNamespaces();
  };
  q('#deployDataPlane').onchange=refreshNamespaces;
  q('#deployNamespace').onchange=refreshCapabilities;
  const refreshSecrets=()=>{
    const keys=pkg.secretKeysByEnvironment?.[q('#deployEnvironment').value] ?? pkg.secretKeys ?? [];
    q('#secretFields').innerHTML=keys.length
      ? `<h3>Required secrets</h3><p class="notice">Encrypted at rest and isolated to ${esc(teamName(teamId))}.</p><div class="form-grid">${keys.map(key=>`<label>${esc(key)}<input class="secret" data-key="${esc(key)}" type="password" required></label>`).join('')}</div>`
      : '<p class="notice success">No secrets required for this profile.</p>';
  };
  q('#deployEnvironment').onchange=()=>{refreshMachines();refreshSecrets();};
  q('#deployInstances').oninput=refreshMachines;
  refreshMachines();
  refreshSecrets();
  q('#deploymentDialog').showModal();
}
function deploymentTargetFields() {
  return {
    packageId:q('#deployPackageId').value, teamId:q('#deployTeamId').value, environment:q('#deployEnvironment').value,
    dataPlaneId:q('#deployDataPlane').value, namespace:q('#deployNamespace').value, capabilityId:q('#deployCapability').value,
    lookupSourceId:q('#deployLookupSource').value || null,
    instances:Number(q('#deployInstances').value),
  };
}
function deploymentSecretFields() {
  return [...q('#secretFields').querySelectorAll('.secret')];
}
function showDeploymentPreflight(title, detail, messages=[]) {
  const banner=q('#deployPreflight'), heading=document.createElement('strong'), text=document.createElement('p');
  heading.textContent=title;
  text.textContent=detail;
  banner.replaceChildren(heading,text);
  if(messages.length) {
    const list=document.createElement('ul');
    for(const message of messages) {
      const item=document.createElement('li');
      item.textContent=message;
      list.append(item);
    }
    banner.append(list);
  }
  banner.hidden=false;
}
function showTeamKey(name, token) {
  q('#teamKeyDialog h2').textContent = 'Delivery team access key';
  q('#teamKeyTeam').textContent = name;
  q('#teamKeyValue').value = token;
  q('#teamKeyDialog').showModal();
  q('#teamKeyValue').select();
}
q('#teamKeyDialog').addEventListener('close', () => { q('#teamKeyValue').value = ''; });
q('#copyTeamKey').onclick = async () => {
  const field = q('#teamKeyValue');
  field.focus(); field.select();
  try { await navigator.clipboard.writeText(field.value); toast('Access key copied'); }
  catch { toast('Press Ctrl+C or Command+C to copy the selected key'); }
};
q('#teamGenerateKey').onchange = event => { q('#teamKeyRole').disabled = !event.target.checked; };

async function issueTeamToken(teamId) {
  try {
    const base = `/api/teams/${encodeURIComponent(teamId)}/tokens`;
    const keys = await api(base);
    const dialog = q('#detailsDialog');
    q('#detailsTitle').textContent = 'Delivery team access keys';
    q('#detailsSubtitle').textContent = teamName(teamId);
    const content = q('#detailsContent');
    content.innerHTML = `<form id="issueKeyForm"><div class="form-grid"><label>Key name<input name="name" required value="Studio access"></label><label>Role<select name="role"><option>Application Manager</option><option>Application Viewer</option></select></label></div><div class="modal-actions"><button class="primary">Generate key</button></div></form>
      <h3>Issued keys</h3>${keys.map(key => `<div class="asset-row"><span><b>${esc(key.name)}</b><small>${esc((key.roles||[]).join(', '))} ·${esc(key.expiresAt ? fmt(key.expiresAt) : 'No expiry')}</small></span>${status(key.status)}${key.status==='ACTIVE' ? `<button data-team-revoke="${esc(key.id)}">Revoke</button>` : ''}</div>`).join('') || '<p>No keys have been issued.</p>'}`;
    content.querySelector('form').onsubmit = async event => {
      event.preventDefault();
      const button = event.submitter || event.currentTarget.querySelector("button.primary");
      if (button.disabled) return;
      button.disabled = true;
      const fields = new FormData(event.currentTarget);
      try {
        const result = await api(base, {method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({name:fields.get('name'), roles:[fields.get('role')]})});
        dialog.close();
        showTeamKey(teamName(teamId), result.token);
      } catch (error) { toast(error.message, true); }
      finally { button.disabled = false; }
    };
    content.querySelectorAll('[data-team-revoke]').forEach(button => {
      button.onclick = async () => {
        if (!confirm('Revoke this access key? Clients using it will lose access.')) return;
        button.disabled = true;
        try { await api(`${base}/${encodeURIComponent(button.dataset.teamRevoke)}`, {method:'DELETE'}); await issueTeamToken(teamId); }
        catch (error) { toast(error.message, true); button.disabled = false; }
      };
    });
    if (!dialog.open) dialog.showModal();
  } catch (error) { toast(error.message, true); }
}
async function lifecycle(id,name){if((name==='kill'||name==='undeploy')&&!confirm(`${name} this application deployment?`))return;try{await api(`/api/deployments/${encodeURIComponent(id)}/${encodeURIComponent(name)}`,{method:'POST'});toast(`${name} completed`);await load()}catch(error){toast(error.message,true);await load()}}
async function packageDetails(packageId,teamId){try{const [artifact,version]=packageId.split(':'),item=await api(`/api/packages/${encodeURIComponent(artifact)}/${encodeURIComponent(version)}?teamId=${encodeURIComponent(teamId)}`),revisions=await api(`/api/revisions/package/${encodeURIComponent(packageId)}`);q('#detailsTitle').textContent=item.applicationName;q('#detailsSubtitle').textContent=`${packageId} · archive contents`;q('#detailsContent').innerHTML=`<div class="detail-grid"><div><small>TARGET</small><b>${esc(item.target)}</b></div><div><small>FILES</small><b>${esc(item.fileCount||0)}</b></div><div><small>STARTERS</small><b>${(item.tasks||[]).filter(x=>x.starter).length}</b></div><div><small>CHECKSUM</small><b title="${esc(item.sha256)}">${esc((item.sha256||'—').slice(0,12))}</b></div></div><h3>Packaged tasks</h3><div class="task-inventory">${(item.tasks||[]).map(task=>`<article><div><b>${esc(task.name)}</b><small>${esc(task.id)} · ${esc(task.activityCount??0)} activities</small></div>${status(task.starter?'STARTER':'SUB TASK')}</article>`).join('')||'<div class="empty">No task descriptors found.</div>'}</div><h3>Environment profiles</h3>${tags(item.environments||[])}<h3>Revision history</h3>${revisionHtml(revisions)}`;q('#detailsDialog').showModal()}catch(error){toast(error.message,true)}}
async function deletePackage(packageId,teamId){if(!confirm(`Permanently delete package ${packageId} from team ${teamName(teamId)}? This removes the stored archive. To restore it, upload it again. All deployments using it must be undeployed first.`))return;try{const [artifact,version]=packageId.split(':');await api(`/api/packages/${encodeURIComponent(artifact)}/${encodeURIComponent(version)}?teamId=${encodeURIComponent(teamId)}`,{method:'DELETE'});toast('Package deleted');await load()}catch(error){toast(error.message,true)}}
/* What each revision of a deployment ran. A revision records only what its action changed, so earlier ones supply the rest. */
function revisionStates(values){const result={},known={};for(const value of [...(values||[])].sort((a,b)=>a.revision-b.revision)){const x=value.snapshot||{};for(const key of ['packageId','environment','instances'])if(x[key]!=null)known[key]=x[key];result[value.revision]=[known.packageId,known.environment,known.instances?`${known.instances} instance${Number(known.instances)===1?'':'s'}`:''].filter(Boolean).join(' · ')}return result}
function revisionHtml(values){const list=values||[],rows=list.slice(0,100);return `<div class="revision-list">${list.length>rows.length?`<p class="notice">Showing the latest ${rows.length} of ${list.length} revisions.</p>`:''}${rows.map(value=>`<article><b>Revision ${esc(value.revision)} · ${esc(value.action)}</b><small>${fmt(value.time)} · ${esc(value.actor)}</small><p>${esc(value.detail||'')}</p></article>`).join('')||'<div class="empty">No revisions recorded yet.</div>'}</div>`}
async function details(id){const serial=state.detailsSerial=(state.detailsSerial||0)+1;try{const item=await api(`/api/deployments/${encodeURIComponent(id)}`),logs=await api(`/api/deployments/${encodeURIComponent(id)}/logs`),revisions=await api(`/api/revisions/deployment/${encodeURIComponent(id)}`),pkg=state.applications.find(x=>x.packageId===item.packageId&&x.teamId===item.teamId);if(serial!==state.detailsSerial)return;/* another application was opened meanwhile */q('#detailsTitle').textContent=item.application;q('#detailsSubtitle').textContent=`${item.packageId} · ${planeName(item.dataPlaneId||item.machine)} · ${item.namespace||'default'}`;const starters=(pkg?.starterTaskIds||Object.keys(item.starterStates||{}));q('#detailsContent').innerHTML=`<div class="detail-grid"><div><small>STATE</small>${status(item.state)}</div><div><small>HEALTH</small>${status(item.health?.status)}</div><div><small>ENVIRONMENT</small><b>${esc(item.environment)}</b></div><div><small>INSTANCES</small><b>${(item.instances||[]).length}/${esc(item.desiredInstances)}</b></div></div>${item.lastError?`<p class="notice failure">${esc(item.lastError)}</p>`:''}<h3>Deployment configuration</h3><div class="form-grid manage-config"><label>Environment<select id="manageEnvironment">${(pkg?.environments||[item.environment]).map(x=>`<option ${x===item.environment?'selected':''}>${esc(x)}</option>`).join('')}</select></label><label>Desired instances<input id="manageInstances" type="number" min="1" max="100" value="${esc(item.desiredInstances)}"></label><label>Health checks<select id="manageHealth"><option value="true" ${item.healthCheckEnabled!==false?'selected':''}>Enabled</option><option value="false" ${item.healthCheckEnabled===false?'selected':''}>Disabled</option></select></label><label>Updated secrets (JSON, optional)<textarea id="manageSecrets" rows="3">{}</textarea></label></div><div class="actions manage-actions"><button onclick="saveDeploymentConfig(${jsArg(id)},false)">Save</button><button class="primary" onclick="saveDeploymentConfig(${jsArg(id)},true)">Save & redeploy</button></div><h3>Starter Tasks</h3><div class="starter-list">${starters.map(taskId=>{const task=(pkg?.tasks||[]).find(x=>x.id===taskId),started=(item.starterStates||{})[taskId]!=='STOPPED';return `<article><div><b>${esc(task?.name||taskId)}</b><small>${esc(taskId)}</small></div>${status(started?'STARTED':'STOPPED')}<button onclick="starterLifecycle(${jsArg(id)},${jsArg(taskId)},'${started?'stop':'start'}')">${started?'Stop':'Start'}</button></article>`}).join('')||'<div class="empty">No Starter Task metadata available.</div>'}</div><h3>Revision history</h3>${revisionHtml(revisions)}<h3>Runtime logs</h3>${(logs||[]).map(x=>`<small>${esc(x.instanceId)}</small><pre>${esc((x.lines||[]).join('\n'))}</pre>`).join('')||'<div class="empty">No runtime logs.</div>'}`;q('#detailsDialog').showModal()}catch(error){toast(error.message,true)}}
async function saveDeploymentConfig(id,redeploy){try{const secrets=JSON.parse(q('#manageSecrets').value||'{}');await api(`/api/deployments/${encodeURIComponent(id)}/configuration`,{method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({environment:q('#manageEnvironment').value,instances:Number(q('#manageInstances').value),healthCheckEnabled:q('#manageHealth').value==='true',secrets,redeploy})});toast(redeploy?'Configuration redeployed':'Configuration saved');await load();await details(id)}catch(error){toast(error.message,true)}}
async function starterLifecycle(deploymentId,taskId,action){try{await api(`/api/deployments/${encodeURIComponent(deploymentId)}/starters/${encodeURIComponent(taskId)}/${action}`,{method:'POST'});toast(`Starter ${action} completed`);await load();await details(deploymentId)}catch(error){toast(error.message,true)}}
async function exportProfile(packageId,teamId,environment){try{const [artifact,version]=packageId.split(':'),response=await request(`/api/packages/${encodeURIComponent(artifact)}/${encodeURIComponent(version)}/environments/${encodeURIComponent(environment)}?teamId=${encodeURIComponent(teamId)}`,{headers:{...(controlPlaneKey?{'X-Admin-Key':controlPlaneKey}:{}),...(state.activeTeam?{'X-Mina-Team':state.activeTeam}:{})}});if(!response.ok)throw Error(await responseErrorText(response,'Export failed'));const blob=await response.blob(),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`${artifact}-${environment}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}catch(error){toast(error.message,true)}}
async function editProfile(packageId,teamId,environment){try{const [artifact,version]=packageId.split(':'),values=await api(`/api/packages/${encodeURIComponent(artifact)}/${encodeURIComponent(version)}/environments/${encodeURIComponent(environment)}?teamId=${encodeURIComponent(teamId)}`);q('#detailsTitle').textContent=`${environment} environment profile`;q('#detailsSubtitle').textContent=`${packageId} · password values must remain blank`;q('#detailsContent').innerHTML=`<p class="notice">Edit the profile JSON or choose a previously exported profile. Secret values remain deployment-scoped.</p><input id="profileUpload" type="file" aria-label="Choose an exported profile file" accept=".json,application/json"><textarea id="profileEditor" aria-label="Profile values as JSON" class="profile-editor" rows="20">${esc(JSON.stringify(values,null,2))}</textarea><label class="profile-redeploy"><input id="profileRedeploy" type="checkbox" checked> Redeploy running applications using this profile</label><div class="actions manage-actions sticky-actions"><button class="primary" onclick="saveProfile(${jsArg(packageId)},${jsArg(teamId)},${jsArg(environment)})">Save profile</button></div>`;q('#profileUpload').onchange=async e=>{if(e.target.files[0])q('#profileEditor').value=await e.target.files[0].text()};q('#detailsDialog').showModal()}catch(error){toast(error.message,true)}}
async function saveProfile(packageId,teamId,environment){try{const [artifact,version]=packageId.split(':'),parsed=JSON.parse(q('#profileEditor').value),values=Array.isArray(parsed)?parsed:parsed.values;if(!Array.isArray(values))throw Error('Profile must be an array or an object containing values');const result=await api(`/api/packages/${encodeURIComponent(artifact)}/${encodeURIComponent(version)}/environments/${encodeURIComponent(environment)}?teamId=${encodeURIComponent(teamId)}`,{method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({values,redeploy:q('#profileRedeploy').checked})});toast(`Profile revision ${result.revision} saved`);q('#detailsDialog').close();await load()}catch(error){toast(error.message,true)}}
async function dataPlaneDetails(id){try{const x=await api(`/api/data-planes/${encodeURIComponent(id)}`);q('#detailsTitle').textContent=x.name;q('#detailsSubtitle').textContent=`${x.type} · ${x.region} · ${x.id}`;q('#detailsContent').innerHTML=`<div class="detail-grid"><div><small>STATUS</small>${status(x.status)}</div><div><small>TUNNEL</small><b>${esc(x.tunnelStatus)}</b></div><div><small>CAPABILITIES</small><b>${esc(x.capabilityCount??0)}</b></div><div><small>APPLICATIONS</small><b>${esc(x.applicationCount??0)}</b></div></div><h3>Namespaces</h3>${tags(x.namespaces)}<h3>Registration</h3><p class="notice">Agent heartbeat endpoint: <code>/api/data-planes/${esc(x.id)}/heartbeat</code></p>`;q('#detailsDialog').showModal()}catch(error){toast(error.message,true)}}
document.querySelectorAll('[data-close]').forEach(x=>x.onclick=()=>x.closest('dialog').close());
q('#packageFile').onchange=async e=>{if(!e.target.files[0])return;const file=e.target.files[0],url=`/api/packages?teamId=${encodeURIComponent(state.assetTeam)}`,send=overwrite=>{const data=new FormData();data.append('file',file);return api(url+(overwrite?'&overwrite=true':''),{method:'POST',body:data})};try{try{await send(false)}catch(error){if(error.status!==409||!/already exists/.test(error.message)||!confirm(`${error.message}\n\nReplace the stored package? No deployment currently uses it.`))throw error;await send(true)}toast(`Package validated for ${teamName(state.assetTeam)}`);await load()}catch(error){toast(error.message,true)}e.target.value=''};
// Sign out forgets the stored credential on this browser; the next API call asks again.
// A directory session is also revoked on the Control Plane; an access key stays valid until it is revoked.
q('#signOut')?.addEventListener('click',async()=>{if(controlPlaneKey.startsWith('mina-sess_')){try{await fetch('/api/auth/logout',{method:'POST',headers:{'X-Admin-Key':controlPlaneKey}})}catch{}}localStorage.removeItem('mina-control-plane-key');localStorage.removeItem('mina-active-team');controlPlaneKey='';location.reload()});
q('#deploymentForm').addEventListener('input',invalidateDeploymentCheck);
q('#deploymentForm').addEventListener('change',invalidateDeploymentCheck);
q('#deploymentDialog').addEventListener('close',invalidateDeploymentCheck);
q('#checkDeployment').onclick=async event=>{
  checkedLookupSource=null;
  const button=event.currentTarget, version=++deploymentFormVersion;
  const data=deploymentTargetFields();
  if(!data.environment || !data.dataPlaneId || !data.namespace || !data.capabilityId) {
    showDeploymentPreflight('Choose a deployment target','Select an environment, data plane, namespace, and Integration Runtime.');
    return;
  }
  if(!Number.isInteger(data.instances) || data.instances<1 || data.instances>100) {
    showDeploymentPreflight('Check the instance count','Enter a whole number from 1 to 100.');
    return;
  }
  button.disabled=true;
  showDeploymentPreflight('Checking readiness','Validating the current deployment settings.');
  const configuredSecretNames=deploymentSecretFields().filter(input=>input.value).map(input=>input.dataset.key);
  try {
    const report=await api('/api/deployments/preflight',{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({...data,configuredSecretNames})});
    if(version!==deploymentFormVersion || !q('#deploymentDialog').open) return;
    checkedLookupSource=report.lookupSource || null;
    showDeploymentPreflight(report.ready?'Target settings passed':'Required secrets are missing',
      report.ready?'The selected package, environment and Integration Runtime are compatible.':'Enter the required values and check readiness again.',
      [...report.missingSecrets.map(name=>`Missing secret: ${name}`),...report.warnings]);
  } catch(error) {
    if(version===deploymentFormVersion && q('#deploymentDialog').open) {
      showDeploymentPreflight('Readiness check failed',error.message);
    }
  } finally { button.disabled=false; }
};
q('#deploymentForm').onsubmit=async event=>{
  event.preventDefault();
  const button=event.submitter;
  if(button) button.disabled=true;
  const secrets=Object.fromEntries(deploymentSecretFields().map(input=>[input.dataset.key,input.value]));
  try {
    await api('/api/deployments',{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({...deploymentTargetFields(),...checkedLookupSource,secrets})});
    q('#deploymentDialog').close();
    toast('Team-isolated application deployment created');
    await load();
  } catch(error) { toast(error.message,true); }
  finally { if(button) button.disabled=false; }
};
// One request per submit: a second click or Enter while it runs does nothing.
function submitOnce(send){
  return async event=>{
    event.preventDefault();
    const form=event.currentTarget,button=event.submitter||form.querySelector('button.primary');
    if(form.dataset.sending)return;
    form.dataset.sending='1';if(button)button.disabled=true;
    try{await send(form)}catch(error){toast(error.message,true);return}
    finally{delete form.dataset.sending;if(button)button.disabled=false}
    await load();
  };
}
q('#dataPlaneForm').onsubmit=submitOnce(async form=>{await api('/api/data-planes',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({name:q('#planeName').value,type:q('#planeType').value,host:q('#planeHost').value,region:q('#planeRegion').value,namespaces:q('#planeNamespaces').value.split(',').map(x=>x.trim()).filter(Boolean),tags:q('#planeTags').value.split(',').map(x=>x.trim()).filter(Boolean),capacity:Number(q('#planeCapacity').value)})});q('#dataPlaneDialog').close();form.reset();toast('Data plane registered')});
q('#capabilityForm').onsubmit=submitOnce(async()=>{await api('/api/capabilities',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({name:q('#capabilityName').value,type:q('#capabilityType').value,version:q('#capabilityVersion').value,dataPlaneId:q('#capabilityPlane').value,namespace:q('#capabilityNamespace').value})});q('#capabilityDialog').close();toast('Capability provisioned')});
q('#resourceForm').onsubmit=submitOnce(async()=>{const global=q('#resourceScope').value==='global';await api('/api/resources',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({name:q('#resourceName').value,type:q('#resourceType').value,scope:q('#resourceScope').value,dataPlaneId:global?'*':q('#resourcePlane').value,configuration:JSON.parse(q('#resourceConfiguration').value||'{}')})});q('#resourceDialog').close();toast('Resource configured')});
q('#teamForm').onsubmit = async event => {
  event.preventDefault();
  const button = event.submitter || event.currentTarget.querySelector("button.primary");
  if (button.disabled) return;
  button.disabled = true;
  const namespaceScopes = [...document.querySelectorAll('#teamScopes input:checked')].map(input => ({dataPlaneId:input.dataset.plane, namespace:input.dataset.namespace}));
  const name = q('#teamName').value;
  const teamId=event.currentTarget.dataset.edit;
  const initialAccessKey = !teamId && q('#teamGenerateKey').checked ? {name:'Initial access key', roles:[q('#teamKeyRole').value]} : null;
  try {
    const result = await api(teamId?`/api/teams/${encodeURIComponent(teamId)}`:'/api/teams', {method:teamId?'PUT':'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({id:q('#teamId').value, name, description:q('#teamDescription').value, kind:'delivery', namespaceScopes, initialAccessKey, sections:typeof chosenSections==='function'?chosenSections():undefined})});
    q('#teamDialog').close();
    event.target.reset();
    q('#teamKeyRole').disabled = false;
    if (result.initialAccessKey) showTeamKey(result.name, result.initialAccessKey.token);
    toast(teamId?'Delivery team saved':'Delivery team provisioned');
    await load();
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
};
q('#principalForm').onsubmit=submitOnce(async()=>{await api('/api/access/principals',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({name:q('#principalName').value,type:q('#principalType').value,teamId:q('#principalTeam').value,permissions:[{role:q('#principalRole').value,scope:q('#principalScope').value,resourceId:q('#principalResource').value}]})});q('#principalDialog').close();toast('Access principal created')});
// One failing endpoint must not blank the console: each section loads on its
// own, keeps its previous data on failure and is listed in a visible banner.
const LOAD_SECTIONS={
  shared:[['health','/api/health'],['applications','/api/applications'],['deployments','/api/deployments'],['observability','/api/observability']],
  technology:[['teams','/api/teams'],['overview','/api/control-plane/overview'],['dataPlanes','/api/data-planes'],['capabilities','/api/capabilities'],['resources','/api/resources'],['principals','/api/access/principals'],['audit','/api/audit?limit=250']],
};
const SECTION_LABELS={health:'Health',applications:'Packages',deployments:'Deployments',observability:'Telemetry',teams:'Teams',overview:'Overview',dataPlanes:'Data planes',capabilities:'Capabilities',resources:'Resources',principals:'Access control',audit:'Audit trail',targets:'Deployment targets',me:'Identity'};
async function loadSections(pairs){
  const results=await Promise.allSettled(pairs.map(([,url])=>api(url)));
  const values={},failed=[];
  const lists=new Set(['applications','deployments','teams','dataPlanes','capabilities','resources','principals','audit']);
  results.forEach((result,index)=>{const [name]=pairs[index];
    if(result.status!=='fulfilled')failed.push({name,message:result.reason?.message||'Unavailable'});
    else if(lists.has(name)&&!Array.isArray(result.value))failed.push({name,message:'Unexpected response'});
    else values[name]=result.value});
  return {values,failed};
}
function showSectionErrors(failed){
  let banner=q('#sectionErrors');
  if(!failed.length){banner?.remove();return}
  if(!banner){banner=document.createElement('section');banner.id='sectionErrors';banner.className='notice failure section-errors';banner.setAttribute('role','status');q('main .hero').after(banner)}
  banner.innerHTML=`<b>Some console sections could not be loaded.</b> The rest of the console still works; these sections show the last data received. <ul>${failed.map(item=>`<li>${esc(SECTION_LABELS[item.name]||item.name)}: ${esc(item.message)}</li>`).join('')}</ul><button type="button" data-section-retry>Retry</button>`;
  banner.querySelector('[data-section-retry]').onclick=()=>load();
}
function renderIdentity(session,me){
  const scope=q('header .scope');if(!scope)return;
  const person=me?.displayName||session.name||'Unknown',teams=me?.teams||[];
  const role=session.teamKind==='technology'?(session.roles||[]).join(', ')||'Owner':(session.roles||[]).join(', ')||'Viewer';
  const teamLabel=session.teamId==='technology-team'?'Technology Team':(teams.find(team=>team.id===session.teamId)?.name||session.team?.name||session.teamId);
  scope.title=`${person} · ${me?.authMethod==='ldap'?`directory account (${me.realmId})`:me?.authMethod||'access key'}`;
  scope.innerHTML=`<span>${esc(person)}</span><b>${esc(teamLabel)}</b><small>${esc(role)}</small>`;
  let switcher=q('#teamSwitcher');
  if(teams.length>1){
    if(!switcher){switcher=document.createElement('select');switcher.id='teamSwitcher';switcher.title='Show and act for one of your teams';switcher.setAttribute('aria-label','Active team');scope.after(switcher);switcher.onchange=()=>{state.activeTeam=switcher.value;if(state.activeTeam)localStorage.setItem('mina-active-team',state.activeTeam);else localStorage.removeItem('mina-active-team');load()}}
    switcher.innerHTML=`<option value="">All my teams (changes: ${esc(teams.find(team=>team.id===session.teamId)?.name||session.teamId)})</option>${teams.map(team=>`<option value="${esc(team.id)}" ${team.id===state.activeTeam?'selected':''}>${esc(team.name)} · ${esc(team.roles.join(', '))}</option>`).join('')}`;
  } else switcher?.remove();
}
async function load() {
  try {
    state.activeTeam=localStorage.getItem('mina-active-team')||'';
    let session = await api('/api/session');
    if (state.activeTeam && !(session.teamIds||[]).includes(state.activeTeam)) { state.activeTeam=''; localStorage.removeItem('mina-active-team'); session = await api('/api/session'); }
    if (!session || typeof session.teamId !== 'string') throw Error('The Control Plane returned an unexpected session');
    const delivery = session.teamKind === 'delivery';
    // The Admin decides which areas a delivery team may open; do not ask for lists that would be refused.
    const levels=session.sections||null,opens=view=>!delivery||!levels||(levels[view==='applicationMonitoring'?'applications':view]||'none')!=='none';
    const shared=LOAD_SECTIONS.shared.filter(([name])=>!['applications','deployments'].includes(name)||opens('applications')||opens('environments'));
    if(!shared.some(([name])=>name==='applications'))Object.assign(state,{applications:[],deployments:[]});
    const pairs=[...shared,['me','/api/auth/me'],...(delivery?[['targets','/api/deployment-targets']]:LOAD_SECTIONS.technology)];
    const {values,failed}=await loadSections(pairs);
    const me=values.me||null;
    if (delivery) {
      const targets=values.targets||{dataPlanes:state.dataPlanes||[],capabilities:state.capabilities||[]};
      const others=(me?.teams||[]).filter(team=>team.id!==session.teamId).map(team=>({id:team.id,name:team.name,kind:'delivery',status:'ACTIVE',namespaceScopes:[]}));
      Object.assign(state,{teams:[session.team,...others], dataPlanes:targets.dataPlanes, capabilities:targets.capabilities,
        assetTeam:session.teamId, overview:null, resources:[], principals:[], audit:[]});
    } else {
      for (const [name] of LOAD_SECTIONS.technology) if (name in values) state[name]=values[name];
      if (!state.teams.some(item => item.id === state.assetTeam)) state.assetTeam = 'technology-team';
    }
    for (const [name] of LOAD_SECTIONS.shared) if (name in values) state[name]=values[name];
    Object.assign(state,{session,me,inventoryUpdatedAt:new Date()});
    showSectionErrors(failed);
    renderIdentity(session,me);
    document.body.toggleAttribute('data-delivery-readonly', delivery && (!(session.roles||[]).includes('Application Manager') || Boolean(levels&&levels.applications!=='manage')));
    const selected = q(`#nav [data-view="${state.view}"]`);
    for (const button of document.querySelectorAll('#nav [data-view]')) button.hidden = delivery && (!opens(button.dataset.view)&&button.dataset.view!=='teams' || !['applications','applicationMonitoring','environments','operationsDesk','teams','workers','production','runtimeOps','insight','changeControl','governance','reliability','apiManagement','delivery'].includes(button.dataset.view));
    q('#nav [data-view="teams"]').textContent=delivery?((me?.teams||[]).length>1?'Your teams':'Your team'):'Delivery teams';
    const health=state.health||{};
    q('#health').textContent = failed.some(item=>item.name==='health') ? 'HEALTH UNKNOWN' : `ONLINE · ${versionLabel(health.version)}`;
    q('#health').classList.toggle('offline', failed.some(item=>item.name==='health'));
    q('#version').textContent = versionLabel(health.version);
    if (selected?.hidden) ([...document.querySelectorAll('#nav [data-view]')].find(button=>!button.hidden)||q('#nav [data-view="teams"]')).click();
    else render();
  } catch (error) {
    q('#health').textContent = 'CONTROL PLANE UNAVAILABLE';
    q('#health').classList.add('offline');
    toast(error.message,true);
  }
}async function editDataPlane(id){const x=state.dataPlanes.find(v=>v.id===id);if(!x)return;const name=await askControlPlaneValue('Data plane name',x.name);if(!name||name===x.name)return;try{await api(`/api/data-planes/${encodeURIComponent(id)}`,{method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({...x,id,name})});toast('Data plane updated');await load()}catch(e){toast(e.message,true)}}
async function editCapability(id){const x=state.capabilities.find(v=>v.id===id);if(!x)return;const name=await askControlPlaneValue('Capability name',x.name);if(!name||name===x.name)return;try{await api(`/api/capabilities/${encodeURIComponent(id)}`,{method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({...x,name})});toast('Capability updated');await load()}catch(e){toast(e.message,true)}}
async function editTeam(id){const x=state.teams.find(v=>v.id===id);if(!x)return;const name=await askControlPlaneValue('Delivery team name',x.name);if(!name||name===x.name)return;try{await api(`/api/teams/${encodeURIComponent(id)}`,{method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({...x,id,name})});toast('Delivery team updated');await load()}catch(e){toast(e.message,true)}}
async function editPrincipal(id){const x=state.principals.find(v=>v.id===id);if(!x)return;const name=await askControlPlaneValue('User/principal name',x.name);if(!name||name===x.name)return;try{await api(`/api/access/principals/${encodeURIComponent(id)}`,{method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({...x,name})});toast('User/principal updated');await load()}catch(e){toast(e.message,true)}}
function renderDataPlanes(){setStats([metric(state.dataPlanes.length,'REGISTERED'),metric(state.dataPlanes.filter(x=>x.status==='ONLINE').length,'RUNNING'),metric(state.dataPlanes.filter(x=>x.type==='kubernetes').length,'KUBERNETES'),metric(state.dataPlanes.reduce((n,x)=>n+(x.applicationCount||0),0),'APPLICATIONS')]);action('Register data plane',()=>q('#dataPlaneDialog').showModal());q('#content').innerHTML=panel('Data planes','Logical runtime boundaries across Kubernetes and on-premises infrastructure',`<div class="cards">${state.dataPlanes.map(x=>`<article class="card"><div class="card-head"><div><small>${esc(x.type).toUpperCase()}</small><b>${esc(x.name)}</b></div>${status(x.status)}</div><dl><dt>Region</dt><dd>${esc(x.region)}</dd><dt>Namespaces</dt><dd>${esc((x.namespaces||[]).join(', '))}</dd><dt>Capacity</dt><dd>${x.capacity||0}</dd></dl><div class="actions"><button onclick="dataPlaneDetails(${jsArg(x.id)})">View</button><button onclick="editDataPlane(${jsArg(x.id)})">Edit</button></div></article>`).join('')}</div>`)}
function renderCapabilities(){setStats([metric(state.capabilities.length,'PROVISIONED'),metric(state.capabilities.filter(x=>x.health==='RUNNING').length,'RUNNING'),metric(new Set(state.capabilities.map(x=>x.dataPlaneId)).size,'DATA PLANES'),metric(new Set(state.capabilities.map(x=>x.type)).size,'CAPABILITY TYPES')]);action('Provision capability',openCapability);const page=limitedRows('capabilities',state.capabilities);q('#content').innerHTML=panel('Capabilities','Product runtimes provisioned into data-plane namespaces',`<div class="cards">${page.rows.map(x=>`<article class="card"><div class="card-head"><div><small>${esc(x.type).toUpperCase()}</small><b>${esc(x.name)}</b></div>${status(x.health)}</div><p>${esc(planeName(x.dataPlaneId))} / ${esc(x.namespace)} · ${esc(x.version)}</p><button onclick="editCapability(${jsArg(x.id)})">Rename</button></article>`).join('')||'<div class="empty">No capabilities provisioned.</div>'}</div>${page.more}`)}
function renderTeams(){const delivery=state.teams.filter(x=>x.kind==='delivery'&&x.status==='ACTIVE');setStats([metric(state.teams.filter(x=>x.status==='ACTIVE').length,'ACTIVE TEAMS'),metric(delivery.length,'DELIVERY TEAMS'),metric(delivery.reduce((n,x)=>n+(x.namespaceScopes||[]).length,0),'ISOLATED NAMESPACES'),metric('TECHNOLOGY','CONTROL PLANE OWNER')]);action('Provision delivery team',openTeam);q('#content').innerHTML=panel('Delivery teams','Assets and namespaces isolated by team',`<div class="cards">${delivery.map(x=>`<article class="card"><div class="card-head"><b>${esc(x.name)}</b>${status(x.status)}</div><p>${esc(x.description||'Delivery team')}</p>${tags((x.namespaceScopes||[]).map(s=>`${planeName(s.dataPlaneId)} / ${s.namespace}`))}<div class="actions"><button onclick="editTeam(${jsArg(x.id)})">Edit configuration</button><button onclick="issueTeamToken(${jsArg(x.id)})">Access keys</button></div></article>`).join('')||'<div class="empty">No delivery teams.</div>'}</div>`)}
function renderAccess(){setStats([metric(state.principals.length,'PRINCIPALS'),metric(state.principals.filter(x=>x.type==='user').length,'USERS'),metric(state.teams.filter(x=>x.kind==='delivery'&&x.status==='ACTIVE').length,'DELIVERY TEAMS'),metric(state.principals.filter(x=>x.type==='idp-group').length,'IDP GROUPS')]);action('Add principal',openPrincipal);const page=limitedRows('access',state.principals);q('#content').innerHTML=panel('Access control','Technology-owned RBAC principals',`<div class="access-list">${page.rows.map(x=>`<div class="principal"><div class="avatar">${esc(String(x.name||x.id||'?').slice(0,2).toUpperCase())}</div><div><b>${esc(x.name||x.id)}</b><small>${esc(x.type)} · ${esc(teamName(x.teamId))}</small></div><div class="actions"><button onclick="editPrincipal(${jsArg(x.id)})">Edit configuration</button></div></div>`).join('')||'<div class="empty">No access principals.</div>'}</div>${page.more}`)}
function ensureActionDialog(){let dialog=q('#applicationActionsDialog');if(dialog)return dialog;dialog=document.createElement('dialog');dialog.id='applicationActionsDialog';dialog.innerHTML='<div class="modal-title"><div><h2 id="applicationActionsTitle">Application actions</h2><small id="applicationActionsSubtitle"></small></div><button type="button" class="icon" data-close aria-label="Close application actions">×</button></div><div id="applicationActionsContent"></div>';document.body.appendChild(dialog);dialog.querySelector('[data-close]').onclick=()=>dialog.close();return dialog}
function ensureLogsDialog(){let dialog=q('#applicationLogsDialog');if(dialog)return dialog;dialog=document.createElement('dialog');dialog.id='applicationLogsDialog';dialog.innerHTML='<div class="modal-title"><div><h2>Runtime logs</h2><small id="applicationLogsSubtitle"></small></div><button type="button" class="icon" data-close aria-label="Close runtime logs">×</button></div><div id="applicationLogsContent"></div>';document.body.appendChild(dialog);dialog.querySelector('[data-close]').onclick=()=>dialog.close();return dialog}
async function deployExisting(id){let item;try{item=await api(`/api/deployments/${encodeURIComponent(id)}`)}catch(error){toast(error.message,true);return}const action=item.state==='RUNNING'?'restart':'start';if(!confirm(`No new configuration is pending. Deploy the existing ${item.packageId} configuration now?`))return;try{await api(`/api/deployments/${encodeURIComponent(id)}/${action}`,{method:'POST'});toast('Existing application configuration deployed');await load()}catch(error){toast(error.message,true);await load()}}
async function deleteDeployment(id){let item;try{item=await api(`/api/deployments/${encodeURIComponent(id)}`)}catch(error){toast(error.message,true);return}if(item.state!=='UNDEPLOYED'){toast('Undeploy the application before deleting it',true);return}if(!confirm(`Permanently delete deployment ${item.application}?`))return;try{await api(`/api/deployments/${encodeURIComponent(id)}`,{method:'DELETE'});toast('Deployment deleted');await load()}catch(error){toast(error.message,true)}}
async function revertDeployment(id,revision){if(!revision)return;if(!confirm(`Revert this application to revision ${revision}?`))return;try{await api(`/api/deployments/${encodeURIComponent(id)}/revert`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({revision})});toast(`Reverted to revision ${revision}`);await load();await details(id)}catch(error){toast(error.message,true)}}
async function viewLogs(id){const dialog=ensureLogsDialog(),content=q('#applicationLogsContent'),serial=state.logsSerial=(state.logsSerial||0)+1;q('#applicationLogsSubtitle').textContent='';content.innerHTML='<p class="notice">Loading runtime logs…</p>';dialog.showModal();try{const [item,logs]=await Promise.all([api(`/api/deployments/${encodeURIComponent(id)}`),api(`/api/deployments/${encodeURIComponent(id)}/logs?lines=2000`)]);if(serial!==state.logsSerial)return;q('#applicationLogsSubtitle').textContent=`${item.application} · ${item.packageId} · ${item.environment}`;content.innerHTML=(logs||[]).map(x=>`<section class="log-instance"><b>${esc(x.instanceId||'runtime')}</b><pre>${esc((x.lines||[]).join('\n'))||'No log output.'}</pre></section>`).join('')||'<div class="empty">No runtime logs are available.</div>'}catch(error){if(serial===state.logsSerial)content.innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}}
async function applicationActions(id){try{const item=await api(`/api/deployments/${encodeURIComponent(id)}`),revisions=await api(`/api/revisions/deployment/${encodeURIComponent(id)}`),ran=revisionStates(revisions),dialog=ensureActionDialog();q('#applicationActionsTitle').textContent=item.application;q('#applicationActionsSubtitle').textContent=`${item.packageId} · ${planeName(item.dataPlaneId||item.machine)} · ${item.namespace||'default'}`;q('#applicationActionsContent').innerHTML=`<div class="action-command-grid"><button class="primary" onclick="deployExisting(${jsArg(id)})">Deploy current configuration</button><button onclick="details(${jsArg(id)});q('#applicationActionsDialog').close()">Config</button><button onclick="viewLogs(${jsArg(id)});q('#applicationActionsDialog').close()">View logs</button><button onclick="details(${jsArg(id)});q('#applicationActionsDialog').close()">History</button>${item.state==='RUNNING'?`<button onclick="lifecycle(${jsArg(id)},'stop');q('#applicationActionsDialog').close()">Stop</button>`:`<button onclick="lifecycle(${jsArg(id)},'start');q('#applicationActionsDialog').close()">Start</button>`}<button class="danger" ${['DEPLOYED','STOPPED','FAILED'].includes(item.state)?'':'disabled title="Stop the deployment before undeploying it"'} onclick="lifecycle(${jsArg(id)},'undeploy');q('#applicationActionsDialog').close()">Undeploy</button><button class="danger" ${item.state!=='UNDEPLOYED'?'disabled':''} onclick="deleteDeployment(${jsArg(id)});q('#applicationActionsDialog').close()">Delete undeployed</button></div><h3>Revert deployment</h3><p class="notice">Choose an earlier recorded revision. Secret values are never exposed or restored by this operation.</p><div class="revert-row"><select id="revertRevision"><option value="">Select revision…</option>${revisions.map(x=>`<option value="${esc(x.revision)}">Revision ${esc(x.revision)} · ${esc(x.action)} · ${esc(fmt(x.time))}${ran[x.revision]?` · ${esc(ran[x.revision])}`:''}</option>`).join('')}</select><button onclick="revertDeployment(${jsArg(id)},q('#revertRevision').value)">Revert</button></div>`;dialog.showModal()}catch(error){toast(error.message,true)}}
async function downloadBackup(id){let response;try{response=await request(`/api/deployments/${encodeURIComponent(id)}/backup`,{headers:{...(controlPlaneKey?{'X-Admin-Key':controlPlaneKey}:{}),...(state.activeTeam?{'X-Mina-Team':state.activeTeam}:{})}})}catch(error){toast(`Backup failed: ${error.message}`,true);return}if(!response.ok){toast(await responseErrorText(response,'Backup failed'),true);return}const blob=await response.blob(),link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=`deployment-${id}-backup.zip`;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)}
async function instanceControl(deploymentId,instanceId,action){try{await api(`/api/deployments/${encodeURIComponent(deploymentId)}/instances/${encodeURIComponent(instanceId)}/${action}`,{method:'POST'});toast(`Instance ${action} requested`);await load();await details(deploymentId)}catch(error){toast(error.message,true)}}
function restoreBackup(id){const input=document.createElement('input');input.type='file';input.accept='.zip';input.onchange=async()=>{if(!input.files[0])return;const send=secrets=>{const data=new FormData();data.append('file',input.files[0]);if(secrets)data.append('secrets',secrets);return api(`/api/deployments/${encodeURIComponent(id)}/restore`,{method:'POST',body:data})};try{try{await send('')}catch(error){if(error.status!==409||!/requires secrets/.test(error.message))throw error;const secrets=await askControlPlaneValue(`${error.message} Enter them as JSON, for example {"DB_PASSWORD":"…"}`,'',true);if(!secrets)throw error;await send(secrets)}toast('Deployment backup restored');await load();await details(id)}catch(error){toast(error.message,true)}};input.click()}
async function compareDeployment(id){try{const value=await api(`/api/deployments/${encodeURIComponent(id)}/compare`),dialog=ensureActionDialog();q('#applicationActionsTitle').textContent='Deployment comparison';q('#applicationActionsSubtitle').textContent=`${id} · current versus latest recorded revision`;q('#applicationActionsContent').innerHTML=Object.keys(value.changes||{}).length?Object.entries(value.changes).map(([key,change])=>`<div class="asset-row"><b>${esc(key)}</b><span>${esc(JSON.stringify(change.from))}</span><span>→ ${esc(JSON.stringify(change.to))}</span></div>`).join(''):'<p class="notice success">No configuration changes detected.</p>';dialog.showModal()}catch(error){toast(error.message,true)}}
const originalDetails=details;details=async function(id){await originalDetails(id);const content=q('#detailsContent');if(!content)return;const serial=state.detailsSerial;let toolbar=content.querySelector('.lifecycle-toolbar');if(!toolbar){toolbar=document.createElement('div');toolbar.className='actions lifecycle-toolbar';toolbar.innerHTML=`<button class="primary" onclick="deployExisting(${jsArg(id)})">Deploy current</button><button onclick="viewLogs(${jsArg(id)})">View logs</button><button onclick="compareDeployment(${jsArg(id)})">Compare</button><button onclick="downloadBackup(${jsArg(id)})">Backup</button><button onclick="restoreBackup(${jsArg(id)})">Restore</button><button onclick="applicationActions(${jsArg(id)})">All actions</button>`;content.prepend(toolbar)}try{const instances=await api(`/api/operator/process-instances?deploymentId=${encodeURIComponent(id)}`);if(serial!==state.detailsSerial||toolbar.isConnected===false)return;if(instances.length&&!content.querySelector('.operator-instances')){const section=document.createElement('section');section.className='operator-instances';section.innerHTML=`<h3>Process instances</h3>${instances.length>100?`<p class="notice">Showing 100 of ${instances.length} process instances.</p>`:''}${instances.slice(0,100).map(instance=>`<div class="asset-row"><div><b>${esc(instance.id)}</b><small>${esc(instance.taskId)} · ${esc(instance.correlationId||'No correlation ID')}</small></div>${status(instance.status)}<span>${esc(instance.durationMs==null?'—':`${instance.durationMs} ms`)}</span>${instance.dataPlaneId==='localhost'?`<div class="actions"><button onclick="instanceControl(${jsArg(id)},${jsArg(instance.id)},'restart')">Restart worker</button></div>`:''}</div>`).join('')}`;content.appendChild(section)}}catch(error){toast(error.message,true)}};
const originalRenderApplications=renderApplications;renderApplications=function(){originalRenderApplications();document.querySelectorAll('#content .app-row').forEach(row=>{row.classList.add('interactive-row');const actionButton=row.querySelector('.actions button');const idMatch=actionButton?.getAttribute('onclick')?.match(/details\('([^']+)'\)/);if(!idMatch)return;const id=idMatch[1];row.addEventListener('dblclick',event=>{if(!event.target.closest('button'))details(id)});const actions=row.querySelector('.actions');const menu=document.createElement('button');menu.textContent='Actions';menu.onclick=()=>applicationActions(id);actions.appendChild(menu)})};
async function renderOperations(){noAction();setStats([]);q('#pageActions').innerHTML='<button class="primary" onclick="renderOperations()">Refresh operations</button>';q('#content').innerHTML=panel('Runtime topology','Data plane → capability → application → runtime instance', '<div class="notice">Loading runtime topology…</div>');try{const [tree,metrics,commands,alerts]=await Promise.all([api('/api/operator/runtime-tree'),api('/api/operator/metrics'),api('/api/operator/commands?limit=30'),api('/api/alerts')]);if(state.view!=='operations')return;/* the operator went to another page */const topology=(tree.dataPlanes||[]).map(plane=>`<article class="card"><div class="card-head"><div><small>DATA PLANE</small><b>${esc(plane.name)}</b></div>${status(plane.status)}</div>${(plane.capabilities||[]).map(cap=>`<div class="environment topology-capability"><b>${esc(cap.name)}</b><small>${esc(cap.namespace||'default')} · ${esc(cap.version||'')}</small>${(cap.applications||[]).map(app=>`<div class="principal"><div class="avatar">APP</div><div><b>${esc(app.application)}</b><small>${esc(app.environment)} · ${esc(app.state)}</small></div><span>${(app.instances||[]).map(instance=>`<em>${esc(instance.id)} · ${esc(instance.taskId)}</em>`).join(' ')||'No runtime instances'}</span></div>`).join('')||'<small>No applications</small>'}</div>`).join('')||'<div class="empty">No capabilities provisioned.</div>'}</article>`).join('')||'<div class="empty">No data planes available.</div>';const planes=tree.dataPlanes||[],capabilities=planes.flatMap(plane=>plane.capabilities||[]),finished=Number(metrics.completed||0)+Number(metrics.failed||0);setStats([metric(planes.length,'DATA PLANES'),metric(capabilities.length,'CAPABILITIES'),metric(capabilities.reduce((count,cap)=>count+(cap.applications||[]).length,0),'APPLICATIONS'),metric((alerts||[]).length,'ALERT RULES')]);const alertRows=(alerts||[]).map(alert=>`<div class="asset-row"><div><b>${esc(alert.name)}</b><small>${esc(alert.type)}</small></div>${status(alert.state)}<span>Value: ${esc(alert.value??'—')} / threshold ${esc(alert.threshold)}</span><time>${fmt(alert.evaluatedAt)}</time></div>`).join('')||'<div class="empty">No alert rules configured.</div>';const commandRows=(commands||[]).slice(0,20).map(item=>`<div class="timeline"><i></i><div><b>${esc(item.action)}</b><span>${esc(item.target)}</span><small>${esc(item.outcome)} · ${esc(item.detail||'')}</small></div><time>${fmt(item.time)}</time></div>`).join('')||'<div class="empty">No command history.</div>';q('#content').innerHTML=panel('Runtime topology','Data plane → capability → application → runtime instance',`<div class="cards">${topology}</div>`)+panel('Application metrics',`${metrics.instances||0} instances · ${finished?`${metrics.successRate||0}% success rate`:'no finished jobs yet'}`, `<div class="stats"><article><b>${esc(metrics.running||0)}</b><small>RUNNING</small></article><article><b>${esc(metrics.completed||0)}</b><small>COMPLETED</small></article><article><b>${esc(metrics.failed||0)}</b><small>FAILED</small></article><article><b>${esc(metrics.requests||0)}</b><small>CONTROL PLANE REQUESTS</small></article></div>`)+panel('Alerts','Offline data planes, failed deployments, unhealthy applications, and resource thresholds',`<div class="asset-list">${alertRows}</div>`)+panel('Command history','Lifecycle and governance operations with outcomes',`<div class="timeline-list">${commandRows}</div>`)}catch(error){if(state.view!=='operations')return;q('#content').innerHTML=panel('Operations unavailable','The operator data could not be loaded',`<p class="notice failure">${esc(error.message)}</p>`)}}
pageMeta.operations=['OPERATE','Operations','Runtime topology, process instances, metrics, alerts, and command history.'];const baseRender=render;render=function(){if(state.view==='operations')return renderOperations();return baseRender()};
function enhanceApplications(){if(state.view!=='applications')return;const actions=q('#pageActions'),search=q('#applicationSearch');if(!actions||!search||q('#applicationStateFilter'))return;const filter=document.createElement('select');filter.id='applicationStateFilter';filter.title='Filter application state';filter.innerHTML='<option value="ALL">All states</option><option value="RUNNING">Running</option><option value="DEPLOYED">Deployed</option><option value="STOPPED">Stopped</option><option value="FAILED">Failed</option>';actions.insertBefore(filter,q('#assetTeamPicker'));const refresh=document.createElement('button');refresh.id='refreshApplications';refresh.textContent='Refresh';refresh.onclick=()=>load();actions.appendChild(refresh);const apply=()=>{const term=search.value.trim().toLowerCase(),selected=filter.value;document.querySelectorAll('#content .app-row.searchable').forEach(row=>{row.hidden=!!(term&&!row.dataset.search.includes(term))||!!(selected!=='ALL'&&!row.dataset.search.includes(selected.toLowerCase()))})};search.oninput=apply;filter.onchange=apply;apply()}
const enhancedRenderApplications=renderApplications;renderApplications=function(){enhancedRenderApplications();enhanceApplications()};
async function bulkDeploymentAction(action){const ids=[...document.querySelectorAll('#content .app-row input[data-deployment-id]:checked')].map(x=>x.dataset.deploymentId);if(!ids.length)return toast('Select at least one deployment',true);if(!confirm(`${action} ${ids.length} selected deployment(s)?`))return;try{await api('/api/deployments/bulk',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action,deploymentIds:ids})});toast(`Bulk ${action} requested`);await load()}catch(error){toast(error.message,true)}}
const baseEnhanceApplications=enhanceApplications;enhanceApplications=function(){baseEnhanceApplications();if(state.view!=='applications'||q('#bulkDeploymentActions'))return;const actions=q('#pageActions'),bulk=document.createElement('span');bulk.id='bulkDeploymentActions';bulk.innerHTML='<button onclick="bulkDeploymentAction(\'start\')">Start selected</button><button onclick="bulkDeploymentAction(\'stop\')">Stop selected</button><button class="danger" onclick="bulkDeploymentAction(\'undeploy\')">Undeploy selected</button>';actions.appendChild(bulk);document.querySelectorAll('#content .app-row').forEach(row=>{const button=row.querySelector('.actions button'),match=button?.getAttribute('onclick')?.match(/details\('([^']+)'\)/);if(!match||row.querySelector('[data-deployment-id]'))return;const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.dataset.deploymentId=match[1];checkbox.title='Select deployment';row.prepend(checkbox)})};
// A second click while the first request still runs must not repeat it (a double redeploy restarts twice).
const runningActions=new Set();
function onceAtATime(run){return async function(id,...rest){if(runningActions.has(id)){toast('The last action on this application is still running',true);return}runningActions.add(id);try{return await run(id,...rest)}finally{runningActions.delete(id)}}}
lifecycle=onceAtATime(lifecycle);saveDeploymentConfig=onceAtATime(saveDeploymentConfig);deployExisting=onceAtATime(deployExisting);revertDeployment=onceAtATime(revertDeployment);instanceControl=onceAtATime(instanceControl);
let telemetryRefreshTimer=null;
function telemetryModal(title,subtitle,body){q('#detailsTitle').textContent=title;q('#detailsSubtitle').textContent=subtitle;q('#detailsContent').innerHTML=body;q('#detailsDialog').showModal()}
async function telemetryDetail(kind){try{const o=await api('/api/observability'),instances=kind==='instances'?await api('/api/operator/process-instances'):[];if(kind==='errors'){const errors=o.requests?.recentErrors||[];const reason=statusCode=>statusCode===401?'Credential missing or invalid':statusCode===404?'Requested API route was not found':statusCode===409?'Operation conflicts with current runtime state':statusCode>=500?'Control Plane or runtime service failed':'Request validation or access was rejected';telemetryModal('Control Plane errors',`${o.summary?.errorCount||0} failed requests · ${o.summary?.errorRate||0}% of requests`,errors.length?`<div class="asset-list">${errors.slice().reverse().map(x=>`<div class="asset-row"><div><b>${esc(x.method)} ${esc(x.path)}</b><small>${esc(reason(x.status))}</small></div>${status(`HTTP ${x.status}`)}<time>${fmt(x.time)}</time></div>`).join('')}</div>`:'<div class="empty">No failed Control Plane requests have been recorded since this process started.</div>')}else if(kind==='instances'){telemetryModal('Running runtime instances',`${instances.length} instance record(s) currently visible`,instances.length?`<div class="asset-list">${instances.length>200?`<p class="notice">Showing 200 of ${instances.length} instances.</p>`:''}${instances.slice(0,200).map(x=>`<div class="asset-row"><div><b>${esc(x.application)}</b><small>${esc(x.taskId)} · ${esc(x.id)}</small></div>${status(x.status)}<span>${esc(x.correlationId||'No correlation ID')}</span><span>${esc(x.dataPlaneId)}</span></div>`).join('')}</div>`:'<div class="empty">No runtime instances are currently reported.</div>')}else if(kind==='requests'){const routes=Object.entries(o.requests?.routes||{}).sort((a,b)=>b[1]-a[1]);telemetryModal('Control Plane requests',`${o.summary?.requestCount||0} requests since this Control Plane process started`,routes.length?`<div class="asset-list">${routes.map(([route,count])=>`<div class="asset-row"><div><b>${esc(route)}</b><small>Control Plane API activity</small></div><b>${esc(count)}</b></div>`).join('')}</div>`:'<div class="empty">No request activity is available for this account.</div>')}else{telemetryModal('Deployed projects',`${(o.applications||[]).length} deployment(s) visible to this credential`,(o.applications||[]).map(x=>`<div class="asset-row"><div><b>${esc(x.name)}</b><small>${esc(x.namespace)} · ${esc(x.dataPlaneId)}</small></div>${status(x.state)}<span>${esc(x.instances)} instance(s)</span></div>`).join('')||'<div class="empty">No deployed projects are visible.</div>')}}catch(error){toast(error.message,true)}}
function bindTelemetryCards(){const cards=[...q('#stats').querySelectorAll('article')];[['requests','Control Plane request count'],['errors','Why requests failed'],['instances','Runtime worker details'],['projects','Deployed project details']].forEach(([kind,label],index)=>{const card=cards[index];if(!card)return;card.classList.add('metric-action');card.title=label;card.onclick=()=>telemetryDetail(kind);card.onkeydown=e=>{if(e.key==='Enter'||e.key===' ')telemetryDetail(kind)};card.tabIndex=0})}
// Live telemetry refreshes only the telemetry data (not the whole console), skips
// hidden tabs and open dialogs, and can be switched off (remembered per browser).
state.telemetryStatic=localStorage.getItem('mina-telemetry-live')==='off';
async function refreshTelemetry(){try{const [observability,metrics]=await Promise.all([api('/api/observability'),api('/api/operator/metrics').catch(()=>state.operatorMetrics)]);state.observability=observability;state.operatorMetrics=metrics;if(state.view==='observability')renderObservability()}catch(error){console.warn('Telemetry refresh failed',error)}}
function setTelemetryLive(live){state.telemetryStatic=!live;localStorage.setItem('mina-telemetry-live',live?'on':'off');configureTelemetryRefresh()}
function configureTelemetryRefresh(){if(telemetryRefreshTimer){clearInterval(telemetryRefreshTimer);telemetryRefreshTimer=null}if(!state.telemetryStatic)telemetryRefreshTimer=setInterval(()=>{if(state.view==='observability'&&document.visibilityState==='visible'&&!document.querySelector('dialog[open]'))refreshTelemetry()},10000)}
renderObservability=function(){const o=state.observability||{},s=o.summary||{},planes=o.dataPlanes||[];setStats([metric(s.requestCount||0,'REQUEST COUNT'),metric(`${s.errorRate||0}%`,'ERROR RATE'),metric(s.runningInstances||0,'RUNNING INSTANCES'),metric(s.applications||0,'APPLICATIONS')]);q('#pageActions').innerHTML=`<button onclick="load()">Refresh now</button><label class="realtime-toggle"><input id="telemetryRealtime" type="checkbox" ${state.telemetryStatic?'':'checked'}> Live refresh <small>${state.telemetryStatic?'static snapshot':'every 10 seconds'}</small></label>`;q('#telemetryRealtime').onchange=e=>{state.telemetryStatic=!e.target.checked;configureTelemetryRefresh();renderObservability()};bindTelemetryCards();const hosts=planes.map(x=>{const t=x.telemetry?.system||x,available=t.memoryTotalBytes!=null;return `<button class="host-telemetry telemetry-action" onclick="dataPlaneDetails(${jsArg(x.id)})"><div class="card-head"><div><small>${esc(x.id)}</small><b>${esc(x.name)}</b></div>${status(x.status)}</div><div class="gauge-grid">${gauge('CPU',t.cpuPercent,`Load ${esc(t.loadAverage??'—')}`)}${gauge('RAM',t.memoryPercent,available?`${bytes(t.memoryUsedBytes)} / ${bytes(t.memoryTotalBytes)}`:'Agent has not reported memory yet','green')}${gauge('Disk',t.diskPercent,t.diskFreeBytes!=null?`${bytes(t.diskFreeBytes)} free`:'Agent has not reported disk yet','amber')}</div><div class="host-footer"><span>${esc(t.processCount??'—')} workers</span><span>Click to inspect machine · ${fmt(x.lastHeartbeat)}</span></div></button>`}).join('')||'<div class="empty">No agent telemetry yet. Start the remote data-plane agent and wait for its next heartbeat.</div>';const errors=(o.requests?.recentErrors||[]).length;q('#content').innerHTML=panel('Host telemetry','Click a machine for its agent connection, namespaces, and runtime configuration.',`<div class="host-telemetry-grid">${hosts}</div>`)+panel('Execution analytics','Task and activity outcomes collected from runtime JSON logs on each data plane.',`<div class="execution-columns"><div><h3>Tasks</h3>${executionRows(state.operatorMetrics?.tasks,'No completed task events have been reported yet.')}</div><div><h3>Activities</h3>${executionRows(state.operatorMetrics?.activities,'No completed activity events have been reported yet.')}</div></div>`)+panel('Request health',errors?`${errors} failed request(s) are available for inspection.`:'No failed requests recorded.',`<div class="bars">${Object.entries(o.requests?.routes||{}).sort((a,b)=>b[1]-a[1]).slice(0,10).map(([name,count])=>`<button class="bar route-action" onclick="telemetryDetail('errors')"><span>${esc(name)}</span><i style="--value:${Math.min(100,Number(count))}%"></i><b>${count}</b></button>`).join('')||'<div class="empty">No request telemetry is available for this account.</div>'}</div>`)};
const enhancedDataPlaneDetails=dataPlaneDetails;dataPlaneDetails=async function(id){await enhancedDataPlaneDetails(id);const content=q('#detailsContent'),plane=state.dataPlanes.find(x=>x.id===id),t=plane?.telemetry?.system||plane;if(!content||!plane)return;content.insertAdjacentHTML('afterbegin',`<div class="machine-inspect-actions"><button class="primary" onclick="telemetryDetail('instances')">View runtime instances</button><button onclick="state.view='observability';renderObservability();q('#detailsDialog').close()">Open live telemetry</button></div><div class="machine-inline-stats"><span>CPU <b>${esc(t?.cpuPercent??'—')}%</b></span><span>RAM <b>${esc(t?.memoryPercent??'—')}%</b></span><span>Disk <b>${esc(t?.diskPercent??'—')}%</b></span><span>Load <b>${esc(t?.loadAverage??'—')}</b></span></div>`)};
load();configureTelemetryRefresh();
