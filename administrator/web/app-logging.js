// Application log limits: size of one log file (MB) and log files kept per worker instance.
// Adds a "Log files" section to the deployment details dialog and the Control Plane default
// to the Applications view. Limits apply when a worker instance next starts.
// API: /api/deployments/{id}/logging and /api/app-logging/defaults (see administrator/app/app_logging.py).
const appLog={defaults:null,defaultsAt:0,serial:0,panelSerial:0};

function appLogText(value){return value?`${prodNumber(value.maxFileSizeMb,2)} MB × ${value.maxFiles} file${Number(value.maxFiles)===1?'':'s'}`:'—'}
function appLogFields(value,limits){
  const size=`<input name="maxFileSizeMb" type="number" inputmode="decimal" min="${esc(limits.minFileSizeMb)}" max="${esc(limits.maxFileSizeMb)}" step="any" required value="${esc(value?.maxFileSizeMb??'')}">`;
  const files=`<input name="maxFiles" type="number" inputmode="numeric" min="${esc(limits.minFiles)}" max="${esc(limits.maxFiles)}" step="1" required value="${esc(value?.maxFiles??'')}">`;
  return field('Log file size (MB)',size,`A log file is rotated when it reaches this size: ${limits.minFileSizeMb} to ${limits.maxFileSizeMb} MB, decimals allowed.`)
    +field('Log files kept',files,`Per worker instance, the active file included: 1 to ${limits.maxFiles}. Each worker keeps at most about size × files of log.`);
}
function appLogBody(form){return {maxFileSizeMb:formNumber(form,'maxFileSizeMb'),maxFiles:formNumber(form,'maxFiles')}}
async function appLogDefaults(force=false){
  if(force||!appLog.defaults||Date.now()-appLog.defaultsAt>30000){appLog.defaults=await api('/api/app-logging/defaults');appLog.defaultsAt=Date.now()}
  return appLog.defaults;
}

function appLogSection(view){
  const source=view.source==='deployment'?'This deployment':'Control Plane default';
  const buttons=(view.canEdit?`<button type="button" data-app-log="edit">Edit log limits</button>`:'')
    +(view.canEditDefault?`<button type="button" data-app-log="default">Edit Control Plane default</button>`:'');
  return `<section id="appLogSection" aria-labelledby="appLogTitle"><h3 id="appLogTitle">Log files</h3>
    <div class="detail-grid"><div><small>FILE SIZE</small><b>${esc(prodNumber(view.effective.maxFileSizeMb,2))} MB</b></div><div><small>FILES KEPT</small><b>${esc(view.effective.maxFiles)}</b></div>
    <div><small>SET BY</small><b>${esc(source)}</b></div><div><small>DEFAULT</small><b>${esc(appLogText(view.default))}</b></div></div>
    <p class="notice">${esc(view.applies)} ${esc(view.enforcement?.message||'')}</p>
    ${buttons?`<div class="actions manage-actions">${buttons}</div>`:''}</section>`;
}

async function appLogRender(id,serial=++appLog.serial){
  const content=q('#detailsContent');if(!content||!q('#detailsDialog')?.open)return;
  let view;try{view=await api(`/api/deployments/${encodeURIComponent(id)}/logging`)}catch(error){view=null;if(serial===appLog.serial)toast(`Log limits: ${error.message}`,true)}
  if(serial!==appLog.serial||!view||content.dataset.appLogDeployment!==id)return;
  content.querySelector('#appLogSection')?.remove();
  const anchor=content.querySelector('.manage-actions');
  if(anchor)anchor.insertAdjacentHTML('afterend',appLogSection(view));else content.insertAdjacentHTML('beforeend',appLogSection(view));
  const section=content.querySelector('#appLogSection');
  section.querySelector('[data-app-log="edit"]')?.addEventListener('click',()=>appLogEdit(id,view));
  section.querySelector('[data-app-log="default"]')?.addEventListener('click',async()=>{if(await appLogEditDefault())appLogRender(id)});
}

async function appLogEdit(id,view){
  const own=view.source==='deployment';
  const body=`<p class="notice">${esc(view.applies)}</p>`
    +checkbox('useDefault',`Use the Control Plane default (${appLogText(view.default)})`,!own)
    +`<div data-app-log-fields>${appLogFields(view.effective,view.limits)}</div>`;
  const pending=prodDialog('Log limits for this deployment',body,{submit:'Save',onSubmit:form=>prodJson(`/api/deployments/${encodeURIComponent(id)}/logging`,
    formChecked(form,'useDefault')?{useDefault:true}:appLogBody(form),'PUT')});
  const dialog=[...document.querySelectorAll('dialog.prod-dialog')].pop();
  const toggle=()=>{const inherit=dialog.querySelector('[name="useDefault"]').checked;dialog.querySelectorAll('[data-app-log-fields] input').forEach(input=>{input.disabled=inherit})};
  dialog?.querySelector('[name="useDefault"]')?.addEventListener('change',toggle);if(dialog)toggle();
  const saved=await pending;
  if(saved){toast(`Log limits saved: ${appLogText(saved.effective)}. They apply when a worker next starts.`);appLogRender(id)}
}

async function appLogEditDefault(){
  let current;try{current=await appLogDefaults(true)}catch(error){toast(error.message,true);return null}
  const saved=await prodDialog('Control Plane default log limits',`<p class="notice">Used by every deployment without its own limits. ${esc(current.applies)}</p>${appLogFields(current,current.limits)}`,
    {submit:'Save default',onSubmit:form=>prodJson('/api/app-logging/defaults',appLogBody(form),'PUT')});
  if(saved){appLog.defaults=saved;appLog.defaultsAt=Date.now();toast(`Control Plane default saved: ${appLogText(saved)}`);if(state.view==='applications')appLogApplicationsPanel()}
  return saved;
}

async function appLogApplicationsPanel(){
  const serial=++appLog.panelSerial;let value;
  try{value=await appLogDefaults()}catch{return}
  if(serial!==appLog.panelSerial||state.view!=='applications'||!q('#content'))return;
  q('#appLogDefaultsPanel')?.remove();
  const button=value.canEdit?`<button type="button" id="appLogDefaultEdit">Edit default</button>`:'';
  q('#content').insertAdjacentHTML('beforeend',`<div id="appLogDefaultsPanel">${panel('Application log files',`Control Plane default for deployments without their own limits. ${value.applies}`,
    `<div class="detail-grid"><div><small>FILE SIZE</small><b>${esc(prodNumber(value.maxFileSizeMb,2))} MB</b></div><div><small>FILES KEPT PER WORKER</small><b>${esc(value.maxFiles)}</b></div></div>`,button)}</div>`);
  q('#appLogDefaultEdit')?.addEventListener('click',appLogEditDefault);
}

// Wrap the console's deployment details and Applications view (admin.js globals).
if(typeof details==='function'){
  const appLogBaseDetails=details;
  details=async function(id,...rest){
    const result=await appLogBaseDetails(id,...rest);
    const content=q('#detailsContent');if(content)content.dataset.appLogDeployment=id;
    await appLogRender(id);
    return result;
  };
}
if(typeof renderApplications==='function'){
  const appLogBaseApplications=renderApplications;
  renderApplications=function(...rest){const result=appLogBaseApplications(...rest);appLogApplicationsPanel();return result};
}
