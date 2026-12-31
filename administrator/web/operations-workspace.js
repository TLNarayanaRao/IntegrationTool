// Presentation preferences are local to this server/browser. Operations use the
// existing authenticated APIs; no credentials or telemetry are stored here.
function opsPreference(key, fallback) { try { return localStorage.getItem(`mina.ops.${key}`) || fallback; } catch { return fallback; } }
function opsSave(key, value) { try { localStorage.setItem(`mina.ops.${key}`,value); } catch { /* Private storage is optional. */ } }
function opsSavedStars() { try { const values=JSON.parse(opsPreference('stars','[]')); return new Set(Array.isArray(values)?values.filter(x=>typeof x==='string'):[]); } catch { return new Set(); } }
const ops={layout:opsPreference('layout','cards'),environment:'',team:'',health:'',label:'',attention:false,favorites:false,
  stars:opsSavedStars(),selected:new Set(),busy:false,sort:'attention',page:0,pageSize:25,live:false,
  refreshTimer:null,request:null,refreshError:'',refreshErrorAt:null,section:''};
function opsCanManage(item) {
  const user=state.session?.identity || state.session || {};
  return user.teamId==='technology-team' || ((user.roles||[]).includes('Application Manager') && user.teamId===item.teamId);
}
function opsEligible(item, action) {
  // Same state rules as the Control Plane (stop is refused for DEPLOYED, allowed for FAILED).
  return opsCanManage(item) && ({start:['DEPLOYED','STOPPED','FAILED'],stop:['RUNNING','FAILED'],restart:['RUNNING']}[action]||[]).includes(item.state);
}
function opsItems() {
  return deskFilter(desk.section==='packages'?state.applications:state.deployments).filter(item=>
    (!ops.environment || (desk.section==='packages'?(item.environments||[]).includes(ops.environment):item.environment===ops.environment)) &&
    (!ops.team || item.teamId===ops.team) &&
    (!ops.health || (item.health?.status || 'UNKNOWN')===ops.health) &&
    (!ops.label || desk.section==='packages' || (item.labels||[]).includes(ops.label)) &&
    (!ops.attention || opsNeedsAttention(item)) &&
    (!ops.favorites || ops.stars.has(item.id)));
}
function deskDuration(seconds) {
  const minutes = Math.floor(Math.max(0, Number(seconds) || 0) / 60), hours = Math.floor(minutes / 60), days = Math.floor(hours / 24);
  if (!minutes) return 'less than a minute';
  if (!hours) return `${minutes} min`;
  return days ? `${days} d ${hours % 24} h` : `${hours} h ${minutes % 60} min`;
}
// Starters of a running application that lost the connection to their server, with their names.
function deskLost(item) {
  if (!Array.isArray(item.reconnecting) || !item.reconnecting.length) return [];
  const tasks = state.applications.find(value => value.packageId === item.packageId && value.teamId === item.teamId)?.taskInventory || [];
  const shown = state.inventoryUpdatedAt ? Math.max(0, (Date.now() - state.inventoryUpdatedAt) / 1000) : 0;
  return item.reconnecting.map(row => ({...row, name: tasks.find(task => task.id === row.taskId)?.name || row.taskId, seconds: Number(row.seconds || 0) + shown}));
}
function deskLostText(row) {
  return `${row.name}: no connection for ${row.atLeast ? 'at least ' : ''}${deskDuration(row.seconds)}`;
}
function deskLostNote(item) {
  const rows = deskLost(item);
  return rows.length ? `<p class="desk-lost" title="${esc(rows.map(deskLostText).join('\n'))}">⚠ ${esc(deskLostText(rows[0]))}${rows.length > 1 ? ` · ${rows.length - 1} more` : ''}</p>` : '';
}
function opsNeedsAttention(item) {
  return item.state==='FAILED' || ['UNHEALTHY','UNRESPONSIVE','DEGRADED','STALE'].includes(item.health?.status) || deskLost(item).some(x=>x.seconds>=60);
}
function opsSorted(items) {
  const name=item=>String(item.application || item.applicationName || item.packageId || '');
  return [...items].sort((left,right)=>{
    if(ops.sort==='attention') {
      const severity=Number(opsNeedsAttention(right))-Number(opsNeedsAttention(left));
      if(severity) return severity;
    }
    if(ops.sort==='environment') {
      const environment=String(left.environment || left.environments?.[0] || '').localeCompare(right.environment || right.environments?.[0] || '');
      if(environment) return environment;
    }
    return name(left).localeCompare(name(right),undefined,{numeric:true}) || String(left.id).localeCompare(String(right.id));
  });
}
function opsPageItems(items) {
  const pages=Math.max(1,Math.ceil(items.length/ops.pageSize));
  ops.page=Math.max(0,Math.min(ops.page,pages-1));
  return {pages, rows:opsSorted(items).slice(ops.page*ops.pageSize,(ops.page+1)*ops.pageSize)};
}
function opsInventoryRows(items, packages) {
  if(packages) return items.map(item=>({
    name:item.applicationName, package:item.packageId, team:teamName(item.teamId),
    environments:(item.environments || []).join(' / '), target:item.target, status:item.status,
    deployments:item.deploymentCount ?? 0,
  }));
  return items.map(item=>({
    id:item.id, name:item.application, package:item.packageId, team:teamName(item.teamId), environment:item.environment,
    dataPlane:planeName(item.dataPlaneId || item.machine), namespace:item.namespace, status:item.state,
    health:item.health?.status, noConnection:deskLost(item).map(x=>`${x.name} (${deskDuration(x.seconds)})`).join(' / '), running:(item.instances || []).filter(instance=>instance.state==='RUNNING').length,
    desired:item.desiredInstances ?? 1, labels:(item.labels || []).join(' / '),
  }));
}
function opsInventoryCsv(rows) {
  const field=value=>{
    const text=String(value ?? '');
    const safe=typeof value==='string' && /^[\s\uFEFF]*[=+@-]|^[\t\r\n]/u.test(text) ? "'"+text : text;
    return '"'+safe.replaceAll('"','""')+'"';
  };
  return [Object.keys(rows[0] || {}),...rows.map(Object.values)].map(row=>row.map(field).join(',')).join('\r\n');
}
function opsExport(format) {
  const packages=desk.section==='packages', rows=opsInventoryRows(opsSorted(opsItems()),packages);
  if(!rows.length) return;
  const contents=format==='csv' ? '\uFEFF'+opsInventoryCsv(rows) : JSON.stringify({asOf:state.inventoryUpdatedAt,rows},null,2);
  const url=URL.createObjectURL(new Blob([contents],{type:format==='csv'?'text/csv;charset=utf-8':'application/json'}));
  const link=document.createElement('a');
  link.href=url;
  link.download=`mina-${packages?'packages':'deployments'}.${format}`;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function opsLabels(item) {
  return (item.labels||[]).length ? `<div class="ops-labels" aria-label="Labels">${item.labels.map(label=>`<em>${esc(label)}</em>`).join('')}</div>` : '';
}
function opsCard(item) {
  const running=(item.instances||[]).filter(x=>x.state==='RUNNING').length;
  const checked=ops.selected.has(item.id), starred=ops.stars.has(item.id);
  return `<article class="ops-app-card ${desk.selected===item.id?'is-selected':''}"><div class="ops-card-top"><label><input type="checkbox" data-ops-select="${esc(item.id)}" ${checked?'checked':''} ${!opsCanManage(item)||ops.busy?'disabled':''} aria-label="Select ${esc(item.application)} for bulk actions"> Select</label><button data-ops-star="${esc(item.id)}" aria-pressed="${starred}" aria-label="Favorite ${esc(item.application)}">${starred?'★':'☆'}</button>${status(item.state)}</div><button class="ops-card-open" data-desk-deployment="${esc(item.id)}"><span class="ops-avatar">${esc((item.application||'A').slice(0,2).toUpperCase())}</span><strong>${esc(item.application)}</strong><small>${esc(item.packageId)}</small><span>${esc(item.environment)} · ${esc(teamName(item.teamId))}</span><small>${esc(planeName(item.dataPlaneId||item.machine))} / ${esc(item.namespace||'default')}</small></button>${deskLostNote(item)}${opsLabels(item)}<div class="ops-card-bottom"><span>${running}/${esc(item.desiredInstances||1)} running</span>${status(item.health?.status||'UNKNOWN')}<button data-desk-deployment="${esc(item.id)}" title="Configuration, starters, logs and history">Manage →</button>${opsCanManage(item)?`<button type="button" data-opd="labels-edit" data-id="${esc(item.id)}" aria-label="Edit the labels of ${esc(item.application)}">Labels</button>`:''}</div></article>`;
}
function opsRenderList() {
  const list=q('.desk-list');if(!list)return;
  const active=document.activeElement;
  const focusSelect=active?.dataset?.opsSelect,focusStar=active?.dataset?.opsStar,focusDeployment=active?.dataset?.deskDeployment;
  const items=opsItems();
  const {pages,rows}=opsPageItems(items);
  // Never retain a bulk target hidden by a changed filter or removed deployment.
  const visible=new Set(items.map(x=>x.id));ops.selected=new Set([...ops.selected].filter(id=>visible.has(id)));
  const count=q('.desk-filters > span');if(count)count.textContent=items.length
    ? `${ops.page*ops.pageSize+1}–${ops.page*ops.pageSize+rows.length} of ${items.length}` : '0 matches';
  list.className=`desk-list ops-layout-${desk.section==='packages'?'packages':ops.layout}`;
  if(desk.section==='packages')list.innerHTML=rows.map(deskPackageRow).join('')||deskEmpty('No packages match','Change your search or filters.');
  else if(ops.layout==='board') {
    const groups=['RUNNING','DEPLOYED','STOPPED','FAILED','UNDEPLOYED'];
    const extra=[...new Set(items.map(x=>x.state))].filter(x=>!groups.includes(x));
    list.innerHTML=[...groups,...extra].map(name=>{const column=rows.filter(x=>x.state===name);return `<section class="ops-board-column"><h3>${esc(name)} <span>${column.length}</span></h3>${column.map(opsCard).join('')||'<p class="ops-empty-column">No applications on this page</p>'}</section>`;}).join('');
  } else list.innerHTML=rows.map(opsCard).join('')||deskEmpty('No applications match','Clear a filter or upload a package to get started.');
  const page=q('#opsPage');
  if(page) {
    page.textContent=`Page ${ops.page+1} of ${pages}`;
    q('[data-ops-page="-1"]').disabled=ops.page===0;
    q('[data-ops-page="1"]').disabled=ops.page+1>=pages;
    document.querySelectorAll('[data-ops-export]').forEach(button=>button.disabled=!items.length);
    q('[data-ops-select-visible]')?.toggleAttribute('disabled',ops.busy||!rows.some(opsCanManage));
  }
  const selected=q('#opsSelected');if(selected)selected.textContent=`${ops.selected.size} selected`;
  document.querySelectorAll('[data-ops-bulk]').forEach(button=>{button.disabled=ops.busy||!items.some(x=>ops.selected.has(x.id)&&opsEligible(x,button.dataset.opsBulk));});
  if(focusSelect||focusStar||focusDeployment) Array.from(list.querySelectorAll('[data-ops-select],[data-ops-star],[data-desk-deployment]'))
    .find(element=>focusSelect?element.dataset.opsSelect===focusSelect:focusStar?element.dataset.opsStar===focusStar:element.dataset.deskDeployment===focusDeployment)?.focus({preventScroll:true});
}
function opsInventoryControls() {
  return `<div class="ops-inventory-tools">
    <label>Sort by <select id="opsSort">${[['attention','Needs attention'],['name','Name'],['environment','Environment']].map(([id,label])=>`<option value="${id}" ${ops.sort===id?'selected':''}>${label}</option>`).join('')}</select></label>
    <label>Rows per page <select id="opsPageSize">${[25,50,100].map(size=>`<option ${ops.pageSize===size?'selected':''}>${size}</option>`).join('')}</select></label>
    <div role="group" aria-label="Export all matching rows"><button data-ops-export="csv">Export CSV</button><button data-ops-export="json">Export JSON</button></div>
    ${desk.section==='deployments'?'<label class="ops-check"><input type="checkbox" id="opsLive"> Live refresh</label>':''}
  </div>`;
}
function opsRefreshStatus() {
  const label=q('#deskInventoryStatus');
  if(!label) return;
  if(ops.refreshErrorAt!==state.inventoryUpdatedAt) ops.refreshError='';
  label.textContent=ops.refreshError || (state.inventoryUpdatedAt
    ? `Updated ${state.inventoryUpdatedAt.toLocaleTimeString()}` : 'Inventory loaded');
  label.classList.toggle('is-stale',!!ops.refreshError);
}
function opsCanRefresh() {
  return ops.live && !ops.busy && document.visibilityState==='visible' && state.view==='applications' && desk.section==='deployments';
}
function opsScheduleRefresh() {
  clearTimeout(ops.refreshTimer);
  if(!opsCanRefresh()) {
    ops.request?.abort();
    return;
  }
  if(!ops.request) ops.refreshTimer=setTimeout(opsRefreshDeployments,20000);
}
async function opsRefreshDeployments() {
  if(!opsCanRefresh() || ops.request) return;
  const controller=new AbortController(), previous=state.deployments, session=state.session;
  ops.request=controller;
  try {
    const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(12000)]);
    const deployments=await api('/api/deployments',{signal},false);
    if(controller.signal.aborted || state.deployments!==previous || state.session!==session || !opsCanRefresh()) return;
    state.deployments=deployments;
    state.inventoryUpdatedAt=new Date();
    ops.refreshError='';
    renderDeskInventoryStats();
    const total=q('[data-desk-section="deployments"] span');
    if(total) total.textContent=String(deployments.length);
    opsRenderList();
  } catch(error) {
    if(controller.signal.aborted || state.deployments!==previous || state.session!==session) return;
    ops.refreshErrorAt=state.inventoryUpdatedAt;
    if([401,403].includes(error.status)) {
      // Require a foreground refresh to reconnect. Hide snapshots for the revoked credentials.
      ops.live=false;
      state.deployments=[];
      state.applications=[];
      desk.selected=null;
      desk.serial++;
      renderApplications();
      ops.refreshError='Access changed. Use Refresh to reconnect.';
    } else {
      ops.refreshError='Refresh failed. Showing the last loaded inventory.';
    }
  } finally {
    ops.request=null;
    opsRefreshStatus();
    opsScheduleRefresh();
  }
}
function opsControls() {
  const packages=desk.section==='packages';
  const environments=[...new Set(state.deployments.map(x=>x.environment).concat(state.applications.flatMap(x=>x.environments||[])).filter(Boolean))].sort();
  const healthFilter = packages ? '' : `<label>Health<select id="opsHealth"><option value="">All health statuses</option>${['HEALTHY','UNRESPONSIVE','STALE','DEGRADED','UNHEALTHY','PENDING','DISABLED','UNKNOWN'].map(value=>`<option ${ops.health===value?'selected':''}>${value}</option>`).join('')}</select></label>`;
  const labels=[...new Set(state.deployments.flatMap(x=>x.labels||[]))].sort((a,b)=>a.localeCompare(b));
  if(!labels.includes(ops.label))ops.label='';  // the last application with it lost it: do not filter by a choice that is gone
  const labelFilter=packages||!labels.length?'':`<label>Label<select id="opsLabel"><option value="">All labels</option>${labels.map(x=>`<option ${ops.label===x?'selected':''}>${esc(x)}</option>`).join('')}</select></label>`;
  return `<div class="ops-controls"><div class="ops-view-switch" role="group" aria-label="Application view">${['cards','list','board'].map(view=>`<button data-ops-layout="${view}" aria-pressed="${ops.layout===view}" ${packages?'disabled':''}>${view==='board'?'Status board':view==='cards'?'Cards':'Compact'}</button>`).join('')}</div><label>Environment<select id="opsEnvironment"><option value="">All environments</option>${environments.map(x=>`<option ${ops.environment===x?'selected':''}>${esc(x)}</option>`).join('')}</select></label><label>Team<select id="opsTeam"><option value="">All visible teams</option>${state.teams.map(x=>`<option value="${esc(x.id)}" ${ops.team===x.id?'selected':''}>${esc(x.name)}</option>`).join('')}</select></label>${healthFilter}${labelFilter}<label class="ops-check"><input id="opsAttention" type="checkbox" ${ops.attention?'checked':''} ${packages?'disabled':''}>Needs attention</label><label class="ops-check"><input id="opsFavorites" type="checkbox" ${ops.favorites?'checked':''} ${packages?'disabled':''}>Favorites</label><button data-ops-clear>Clear filters</button></div>${packages?'':`<div class="ops-bulk-bar"><button data-ops-select-visible>Select visible</button><button data-ops-clear-selection>Clear selection</button><b id="opsSelected">0 selected</b><button data-ops-bulk="start">▶ Start</button><button data-ops-bulk="stop">■ Stop</button><button data-ops-bulk="restart">↻ Restart</button><small>Actions require confirmation; server permissions apply.</small></div>`}`;
}
function opsConfirm(action, targets) {
  return new Promise(resolve=>{
    const modal=document.createElement('dialog');modal.className='ops-confirm';modal.setAttribute('aria-label','Confirm application operation');
    modal.innerHTML=`<form method="dialog"><h2>Confirm ${esc(action)}</h2><p>This changes ${targets.length} application deployment(s). ${action==='stop'||action==='restart'?'Processing may be interrupted.':''}</p><ul>${targets.map(x=>`<li><b>${esc(x.application)}</b> · ${esc(x.environment)} · ${esc(teamName(x.teamId))}<small>${esc(x.id)}</small></li>`).join('')}</ul><p>Only selected applications eligible for this action are included. Each deployment is checked again before execution.</p><div class="modal-actions"><button value="cancel" autofocus>Cancel</button><button class="primary" value="confirm">Confirm ${esc(action)}</button></div></form>`;
    modal.addEventListener('close',()=>{const accepted=modal.returnValue==='confirm';modal.remove();resolve(accepted);},{once:true});document.body.append(modal);modal.showModal();
  });
}
async function opsBulk(action) {
  if(ops.busy || !['start','stop','restart'].includes(action))return;
  const targets=opsItems().filter(x=>ops.selected.has(x.id)&&opsEligible(x,action));if(!targets.length)return;
  ops.busy=true;opsRenderList();
  try {
    if(!await opsConfirm(action,targets))return;
    const modal=document.createElement('dialog');modal.className='ops-results';modal.setAttribute('aria-label','Operation results');
    modal.innerHTML='<form method="dialog"><h2>Operation results</h2><p role="status" id="opsProgress">Working…</p><div id="opsResults"></div><p>Closing this window does not cancel requests already sent.</p><button>Close</button></form>';
    modal.addEventListener('close',()=>modal.remove(),{once:true});document.body.append(modal);modal.showModal();
    const rows=modal.querySelector('#opsResults'),progress=modal.querySelector('#opsProgress');let complete=0;
    for(const item of targets) {
      let message,ok=false;
      try {
        const latest=await api(`/api/deployments/${encodeURIComponent(item.id)}`);
        if(!opsEligible(latest,action))message='Skipped: state or permissions changed.';
        else {await api(`/api/deployments/${encodeURIComponent(item.id)}/${action}`,{method:'POST'});message='Request accepted. Verify status/health in the inspector.';ok=true;ops.selected.delete(item.id);}
      } catch(error) {message=`Failed: ${error.message}`;}
      const row=document.createElement('p');row.className=ok?'ops-success':'ops-warning';row.textContent=`${item.application} (${item.environment}): ${message}`;rows.append(row);progress.textContent=`${++complete} of ${targets.length} processed`;
    }
    await load();
  } finally {ops.busy=false;opsRenderList();if(ops.live)opsScheduleRefresh();}
}
function opsTheme(value) {
  if(!['ocean','slate','light','system'].includes(value))value='ocean';
  opsSave('theme',value);const effective=value==='system'?(matchMedia('(prefers-color-scheme: dark)').matches?'slate':'light'):value;
  document.documentElement.dataset.cpTheme=effective;
}
if(typeof document!=='undefined') {
  if(!['cards','list','board'].includes(ops.layout))ops.layout='cards';
  opsTheme(opsPreference('theme','ocean'));
  const themes=document.createElement('label');themes.className='ops-theme';themes.innerHTML='<span>Theme</span><select aria-label="Control Plane theme"><option value="ocean">Ocean dark</option><option value="slate">Slate dark</option><option value="light">Light</option><option value="system">System</option></select>';
  const select=themes.querySelector('select');select.value=opsPreference('theme','ocean');select.onchange=()=>opsTheme(select.value);document.querySelector('body>header').append(themes);
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{if(opsPreference('theme','ocean')==='system')opsTheme('system');});
  const previousApps=renderApplications;
  renderApplications=function(){
    if(ops.section!==desk.section) { ops.section=desk.section; ops.page=0; }
    if(desk.section==='packages'){ops.health='';ops.attention=false;ops.favorites=false;ops.selected.clear();}
    previousApps({renderRows:false});
    q('.desk-filters').insertAdjacentHTML('afterend',opsControls()+opsInventoryControls());
    q('.desk-list').insertAdjacentHTML('afterend','<nav class="ops-pagination" aria-label="Inventory pages"><button data-ops-page="-1">Previous</button><span id="opsPage" role="status"></span><button data-ops-page="1">Next</button></nav>');
    const update=(model,key,event)=>{model[key]=event.target.type==='checkbox'?event.target.checked:event.target.value;ops.page=0;opsRenderList();};
    for(const [id,key] of [['opsEnvironment','environment'],['opsTeam','team'],['opsAttention','attention'],['opsFavorites','favorites'],['opsSort','sort']]) q('#'+id).onchange=event=>update(ops,key,event);
    const health=q('#opsHealth');
    if(health) health.onchange=event=>update(ops,'health',event);
    const label=q('#opsLabel');
    if(label) label.onchange=event=>update(ops,'label',event);
    q('#deskSearch').oninput=event=>update(desk,'query',event);
    q('#deskState').onchange=event=>update(desk,'state',event);
    q('#deskPlane').onchange=event=>update(desk,'plane',event);
    q('#opsPageSize').onchange=event=>{ops.pageSize=Number(event.target.value);ops.page=0;opsRenderList();};
    const live=q('#opsLive');
    if(live) {
      live.checked=ops.live;
      live.onchange=()=>{
        ops.live=live.checked;
        if(ops.live) void opsRefreshDeployments();
        opsScheduleRefresh();
      };
    }
    opsRefreshStatus();
    opsScheduleRefresh();
    opsRenderList();
  };
  // The existing Packages/Deployments toggle calls this global directly.
  renderControlDeskApps=renderApplications;deskRenderList=opsRenderList;
  q('#content').addEventListener('change',event=>{const id=event.target.dataset.opsSelect;if(id){event.target.checked?ops.selected.add(id):ops.selected.delete(id);opsRenderList();}});
  q('#content').addEventListener('click',event=>{
    const button=event.target.closest('button');if(!button)return;
    if(button.dataset.opsLayout){ops.layout=button.dataset.opsLayout;opsSave('layout',ops.layout);renderApplications();}
    if(button.dataset.opsStar){const id=button.dataset.opsStar;ops.stars.has(id)?ops.stars.delete(id):ops.stars.add(id);opsSave('stars',JSON.stringify([...ops.stars]));opsRenderList();}
    if(button.hasAttribute('data-ops-select-visible')){opsPageItems(opsItems()).rows.filter(opsCanManage).forEach(x=>ops.selected.add(x.id));opsRenderList();}
    if(button.hasAttribute('data-ops-clear-selection')){ops.selected.clear();opsRenderList();}
    if(button.hasAttribute('data-ops-clear')){ops.environment='';ops.team='';ops.health='';ops.label='';ops.attention=false;ops.favorites=false;ops.page=0;desk.query='';desk.state='ALL';desk.plane='ALL';renderApplications();}
    if(button.dataset.opsPage){ops.page+=Number(button.dataset.opsPage);opsRenderList();}
    if(button.dataset.opsExport)opsExport(button.dataset.opsExport);
    if(button.dataset.opsBulk)opsBulk(button.dataset.opsBulk).catch(error=>toast(error.message,true));
  });
  q('#nav').addEventListener('click',opsScheduleRefresh);
  setInterval(()=>deskRefreshHome().catch(error=>console.warn('Overview refresh failed',error)),DESK_HOME_SECONDS*1000);
  document.addEventListener('visibilitychange',opsScheduleRefresh);
  document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')){event.preventDefault();if(typeof opdSearch==='function')return opdSearch();deskNavigate('applications');q('#deskSearch')?.focus();}});
}
