// Operator workspace layered on the existing, API-backed Control Plane actions.
const desk = {query:'', state:'ALL', plane:'ALL', section:'deployments', selected:null, tab:'overview', serial:0, metricsStart:'', metricsEnd:''};
const deskId = value => encodeURIComponent(value);
const deskValue = value => value == null || value === '' ? '—' : String(value);
const deskTime = value => value ? fmt(value) : 'No report yet';
const deskEmpty = (title, detail) => `<div class="desk-empty"><span>◇</span><b>${esc(title)}</b><p>${esc(detail)}</p></div>`;
const deskIcon = stateName => ({RUNNING:'●', FAILED:'!', STOPPED:'■', DEPLOYED:'◌', UNDEPLOYED:'—'})[stateName] || '◌';
const deskCanWrite = () => state.session?.teamKind !== 'delivery' || state.session.roles.includes('Application Manager');
const deskLog = {deployment:null, rows:[], query:'', level:'', instance:'', limit:400};
const deskLogLevels = ['TRACE','DEBUG','INFO','WARN','ERROR','FATAL'];
// Mirrors ALLOWED_ACTIONS in administrator/app/main.py so the console never offers
// an action the Control Plane always refuses (for example undeploying a RUNNING app).
const DESK_ACTION_STATES = {start:['DEPLOYED','STOPPED','FAILED'], stop:['RUNNING','FAILED'], restart:['RUNNING','STOPPED','FAILED'], kill:['RUNNING'], undeploy:['DEPLOYED','STOPPED','FAILED']};
const deskActionAllowed = (action, stateName) => (DESK_ACTION_STATES[action] || []).includes(stateName);

function deskNavigate(view) {
  const target = q(`#nav [data-view="${view}"]`);
  if (target) target.click();
}

// What makes an application need attention: its own problem first, then a lost connection.
function deskIssueStatus(item) {
  if (!opsNeedsAttention(item)) return item.state;
  if (item.state === 'FAILED') return item.state;
  return ['UNHEALTHY','UNRESPONSIVE','DEGRADED','STALE'].includes(item.health?.status) ? item.health.status : 'NO CONNECTION';
}

// The overview stays open on wall screens: it reads the inventory again every 30 seconds.
const DESK_HOME_SECONDS = 30;
async function deskRefreshHome() {
  if (state.view !== 'home' || document.visibilityState !== 'visible' || document.querySelector('dialog[open]')) return;
  const session = state.session, technology = session?.teamId === 'technology-team';
  const wanted = [['deployments','/api/deployments'], ...(technology ? [['dataPlanes','/api/data-planes'],['overview','/api/control-plane/overview'],['channels','/api/production/notification-channels']] : [])];
  const answers = await Promise.allSettled(wanted.map(([, url]) => api(url, {}, false)));
  if (state.view !== 'home' || state.session !== session) return;
  const failed = answers.filter(answer => answer.status !== 'fulfilled').length;
  answers.forEach((answer, index) => { if (answer.status === 'fulfilled') state[wanted[index][0]] = answer.value; });
  if (!failed) state.inventoryUpdatedAt = new Date();
  state.homeStale = failed > 0;
  // Do not take the keyboard focus away from somebody who moves through the page.
  const focused = q('#content').contains(document.activeElement) ? document.activeElement.dataset : null;
  renderHome();
  if (focused?.deskDeployment || focused?.deskPlane) [...q('#content').querySelectorAll('[data-desk-deployment],[data-desk-plane]')]
    .find(button => button.dataset.deskDeployment === focused.deskDeployment && button.dataset.deskPlane === focused.deskPlane)?.focus({preventScroll:true});
}

function renderControlDeskHome() {
  const active = state.deployments.filter(item => item.state !== 'UNDEPLOYED');
  const running = active.filter(item => item.state === 'RUNNING');
  const failed = active.filter(opsNeedsAttention);
  const online = state.dataPlanes.filter(item => item.status === 'ONLINE');
  setStats([
    metric(`${running.length}/${active.length}`, 'APPLICATIONS RUNNING', `${failed.length} need attention`),
    metric(`${online.length}/${state.dataPlanes.length}`, 'DATA PLANES ONLINE'),
    metric(state.capabilities.filter(item => item.health === 'RUNNING').length, 'HEALTHY CAPABILITIES'),
    metric(`${state.observability.summary?.errorRate ?? 0}%`, 'CONTROL PLANE ERROR RATE'),
  ]);
  q('#pageActions').innerHTML = '<button data-desk-nav="applications" class="primary">Open application workspace</button>';
  q('#pageActions [data-desk-nav]').onclick = () => deskNavigate('applications');
  const silent = (state.channels || []).filter(channel => channel.delivery?.waiting).map(channel => `<button class="desk-issue" data-desk-channels><span class="desk-status-dot failed"></span><span><b>${esc(channel.name)}</b><small>Messages are not delivered · ${esc(channel.delivery.waiting)} waiting since ${esc(fmt(channel.delivery.waitingSince))}</small></span>${status('NOT REACHABLE')}</button>`).join('');
  const attention = [...failed, ...active.filter(item => item.state === 'STOPPED')].slice(0, 8);
  const fleet = state.dataPlanes.map(item => {
    const system = item.telemetry?.system || item;
    return `<button class="desk-fleet-item" data-desk-plane="${esc(item.id)}"><span class="desk-status-dot ${esc((item.status||'unknown').toLowerCase())}"></span><span><b>${esc(item.name)}</b><small>${esc(item.type)} · ${esc(item.region||'local')}</small></span>${status(item.status)}<em>CPU ${esc(deskValue(system.cpuPercent))}% · RAM ${esc(deskValue(system.memoryPercent))}%</em></button>`;
  }).join('') || deskEmpty('No data planes', 'Register a data plane to connect the first runtime.');
  const issues = attention.map(item => `<button class="desk-issue" data-desk-deployment="${esc(item.id)}"><span class="desk-status-dot ${opsNeedsAttention(item) ? 'failed' : esc(String(item.state||'unknown').toLowerCase())}"></span><span><b>${esc(item.application)}</b><small>${esc(item.environment)} · ${esc(planeName(item.dataPlaneId||item.machine))}</small>${deskLost(item).slice(0,3).map(row=>`<small class="desk-lost-line">${esc(deskLostText(row))}</small>`).join('')}</span>${status(deskIssueStatus(item))}</button>`).join('') || (silent ? '' : '<div class="desk-positive">No visible applications need attention.</div>');
  const recent = (state.overview?.recentActivity || []).slice(0, 8).map(item => `<div class="desk-event"><i></i><span><b>${esc(item.action)}</b><small>${esc(item.target)} · ${esc(item.detail||'')}</small></span><time>${deskTime(item.time)}</time></div>`).join('') || deskEmpty('No recent operations', 'Provisioning and lifecycle actions will appear here.');
  q('#content').innerHTML = `<div class="desk-home-banner"><div><small>OPERATIONS CENTER</small><h2>Run your integration estate from one place.</h2><p>Live status from the Control Plane and its data-plane agents. Select an application to inspect, configure, or operate it.</p><p class="desk-help" id="deskHomeUpdated" role="status">${state.homeStale ? 'Refresh failed. Showing the last loaded status.' : state.inventoryUpdatedAt ? `Updated ${esc(state.inventoryUpdatedAt.toLocaleTimeString())} · refreshes every ${DESK_HOME_SECONDS} seconds` : ''}</p></div><div class="desk-home-actions"><button class="primary" data-desk-nav="applications">Manage applications →</button><button data-desk-nav="observability">Explore telemetry</button></div></div><div class="desk-home-grid"><section class="desk-surface"><div class="desk-surface-head"><div><small>FLEET</small><h3>Connected data planes</h3></div><button data-desk-nav="dataPlanes">View all →</button></div>${fleet}</section><section class="desk-surface"><div class="desk-surface-head"><div><small>PRIORITY</small><h3>Needs attention</h3></div><button data-desk-nav="applications">Applications →</button></div>${silent}${issues}${failed.length > 8 ? `<p class="desk-help">The first 8 of ${failed.length}. Applications → Needs attention shows all.</p>` : ''}</section><section class="desk-surface desk-span"><div class="desk-surface-head"><div><small>ACTIVITY</small><h3>Recent operations</h3></div><button data-desk-nav="audit">Audit trail →</button></div>${recent}</section></div>`;
}

function deskFilter(items) {
  const query = desk.query.toLowerCase();
  return items.filter(item => {
    if (desk.section === 'deployments' && desk.state !== 'ALL' && item.state !== desk.state) return false;
    if (desk.section === 'deployments' && desk.plane !== 'ALL' && (item.dataPlaneId || item.machine) !== desk.plane) return false;
    return !query || [item.application, item.applicationName, item.packageId, item.environment, item.namespace, item.target, item.state, teamName(item.teamId), planeName(item.dataPlaneId||item.machine), ...(item.labels||[])].join(' ').toLowerCase().includes(query);
  });
}

function deskDeploymentRow(item) {
  const selected = item.id === desk.selected;
  const count = (item.instances||[]).filter(instance => instance.state === 'RUNNING').length;
  return `<button class="desk-deployment ${selected?'selected':''}" data-desk-deployment="${esc(item.id)}" aria-selected="${selected}"><span class="desk-app-avatar">${esc((item.application||'A').slice(0, 2).toUpperCase())}</span><span class="desk-app-name"><b>${esc(item.application)}</b><small>${esc(item.packageId)} · ${esc(teamName(item.teamId))}</small></span><span class="desk-app-location"><b>${esc(item.environment||'—')}</b><small>${esc(planeName(item.dataPlaneId||item.machine))} / ${esc(item.namespace||'default')}</small></span><span class="desk-app-runtime"><b>${count}/${esc(item.desiredInstances||1)}</b><small>instances</small></span><span class="desk-app-state">${status(item.state)}<small>${esc(item.health?.status||'Awaiting health')}</small></span><span class="desk-row-arrow">→</span></button>`;
}

function deskPackageRow(item) {
  return `<div class="desk-package"><span class="desk-package-icon">▣</span><span><b>${esc(item.applicationName)}</b><small>${esc(item.packageId)} · ${esc(item.target)} · ${esc(teamName(item.teamId))}</small></span><span>${status(item.status)}</span><span class="desk-package-env">${(item.environments||[]).map(env=>`<em>${esc(env)}</em>`).join('')}</span><span class="desk-package-actions"><button data-desk-package="inspect" data-package="${esc(item.packageId)}" data-team="${esc(item.teamId)}">Inspect</button><button class="primary" data-desk-package="deploy" data-package="${esc(item.packageId)}" data-team="${esc(item.teamId)}">Deploy</button><button class="danger" data-desk-package="delete" data-package="${esc(item.packageId)}" data-team="${esc(item.teamId)}" title="Delete this package archive">Delete</button></span></div>`;
}

function renderDeskInventoryStats() {
  const active = state.deployments.filter(item => item.state !== 'UNDEPLOYED');
  setStats([
    metric(state.applications.length, 'ARCHIVES'),
    metric(active.length, 'ACTIVE DEPLOYMENTS'),
    metric(active.filter(item=>item.state==='RUNNING').length, 'RUNNING'),
    metric(active.filter(item=>item.state==='FAILED').length, 'FAILED'),
  ]);
}

function renderControlDeskApps({renderRows = true} = {}) {
  renderDeskInventoryStats();
  q('#pageActions').innerHTML = '<button id="deskRefresh">Refresh</button><button class="primary" id="deskUpload">Upload package</button>';
  q('#deskRefresh').onclick = () => load();
  q('#deskUpload').hidden = !deskCanWrite();
  if (state.session?.teamKind !== 'delivery') q('#deskUpload').textContent = `Upload package · ${teamName(state.assetTeam)}`;
  q('#deskUpload').onclick = () => q('#packageFile').click();
  q('#content').innerHTML = `<div class="desk-workspace"><div class="desk-workspace-main"><div class="desk-toolbar"><div class="desk-switch"><button data-desk-section="deployments" class="${desk.section==='deployments'?'active':''}">Deployments <span>${state.deployments.length}</span></button><button data-desk-section="packages" class="${desk.section==='packages'?'active':''}">Packages <span>${state.applications.length}</span></button></div><span class="desk-live" id="deskInventoryStatus" role="status"><i></i> Inventory loaded</span></div><div class="desk-filters"><label class="desk-search">⌕ <input id="deskSearch" type="search" placeholder="Search name, environment, team, package…" value="${esc(desk.query)}" autocomplete="off"></label><select id="deskState" aria-label="Filter by status"><option value="ALL">All states</option>${['RUNNING','DEPLOYED','STOPPED','FAILED','UNDEPLOYED'].map(value=>`<option value="${value}" ${desk.state===value?'selected':''}>${value}</option>`).join('')}</select><select id="deskPlane" aria-label="Filter by data plane"><option value="ALL">All data planes</option>${state.dataPlanes.map(value=>`<option value="${esc(value.id)}" ${desk.plane===value.id?'selected':''}>${esc(value.name)}</option>`).join('')}</select><span>${desk.section==='deployments'?state.deployments.length:state.applications.length} shown</span></div><div class="desk-list">${!renderRows ? '' : desk.section==='deployments'?(deskFilter(state.deployments).map(deskDeploymentRow).join('')||deskEmpty('No deployments match', 'Change the filters, or deploy an uploaded package.')):(deskFilter(state.applications).map(deskPackageRow).join('')||deskEmpty('No packages match', 'Upload an application archive to start a deployment.'))}</div></div><div id="deskInspector" class="desk-inspector">${desk.selected&&desk.section==='deployments'?'<div class="desk-loading">Loading application…</div>':deskEmpty('Select an application', 'Its configuration, starters, logs, revisions, and health will appear here.')}</div></div>`;
  q('#deskSearch').oninput = event => {desk.query=event.target.value;deskRenderList()};
  q('#deskState').disabled = desk.section === 'packages';
  q('#deskPlane').disabled = desk.section === 'packages';
  q('#deskState').onchange = event => {desk.state=event.target.value;deskRenderList()};
  q('#deskPlane').onchange = event => {desk.plane=event.target.value;deskRenderList()};
  if (desk.selected && desk.section === 'deployments') deskInspect(desk.selected);
}

function deskRenderList() {
  const items = deskFilter(desk.section === 'deployments' ? state.deployments : state.applications);
  q('.desk-filters > span').textContent = `${items.length} shown`;
  q('.desk-list').innerHTML = items.map(desk.section === 'deployments' ? deskDeploymentRow : deskPackageRow).join('') || deskEmpty('No matches', 'Try a different search or filter.');
}

function deskMetricsQuery(format = 'json') {
  const query = new URLSearchParams({format});
  if (desk.metricsStart) query.set('start', desk.metricsStart);
  if (desk.metricsEnd) query.set('end', desk.metricsEnd);
  return query;
}

function deskMetricsBody(report) {
  const ms = value => Number(value).toLocaleString(undefined, {maximumFractionDigits:3});
  return `<div class="desk-inline-tools"><span>Collection ${report.enabled ? 'enabled' : 'paused'}</span>
    ${report.canConfigure && (report.supported || report.enabled) ? `<button data-desk-metrics-toggle="${!report.enabled}">${report.enabled ? 'Pause collection' : 'Enable collection'}</button>` : ''}</div>
    ${report.supported ? '' : '<p class="desk-help">Activity timing collection is available on host-based data planes.</p>'}
    <p class="desk-help">Dates are inclusive and use UTC. Leave both empty for all recorded days.</p>
    <div class="desk-detail-grid"><label>From <input type="date" id="deskMetricsStart" value="${esc(report.start || '')}"></label>
    <label>Through <input type="date" id="deskMetricsEnd" value="${esc(report.end || '')}"></label></div>
    <div class="desk-inline-tools"><span>${esc(report.count??0)} activity timings · ${esc(report.failed??0)} failures</span>
    <button data-desk-metrics-report>Refresh report</button><button data-desk-metrics-csv>Export CSV</button></div>
    ${report.truncated ? '<p class="desk-help">Showing the 200 activities with the highest total time. CSV includes every recorded invocation in the range.</p>' : ''}
    ${report.activities?.length ? `<div class="activity-metrics-table" tabindex="0" aria-label="Activity timings"><table><thead><tr><th>Activity</th><th>Calls</th><th>Failed</th><th>Min ms</th><th>Avg ms</th><th>Max ms</th><th>Total ms</th></tr></thead>
    <tbody>${report.activities.map(row => `<tr><th>${esc(row.activityName)}<small>${esc(row.taskId)} · ${esc(row.operation || row.activityType)}</small></th><td>${esc(row.count)}</td><td>${esc(row.failed)}</td><td>${ms(row.minMs)}</td><td>${ms(row.averageMs)}</td><td>${ms(row.maxMs)}</td><td>${ms(row.totalMs)}</td></tr>`).join('')}</tbody></table></div>` : deskEmpty('No activity timings recorded', 'Enable collection and execute the application, or change the date range.')}`;
}

async function deskExportMetrics(id) {
  let destination;
  if (window.showSaveFilePicker) {
    const handle = await window.showSaveFilePicker({suggestedName:`activity-metrics-${id}.csv`, types:[{description:'CSV report', accept:{'text/csv':['.csv']}}]});
    destination = await handle.createWritable();
  }
  try {
    const response = await request(`/api/deployments/${deskId(id)}/activity-metrics?${deskMetricsQuery('csv')}`, {headers:{...(controlPlaneKey?{'X-Admin-Key':controlPlaneKey}:{}),...(state.activeTeam?{'X-Mina-Team':state.activeTeam}:{})}});
    if (!response.ok) throw Error(apiErrorText((await response.json().catch(() => ({})))?.detail, 'Report export failed'));
    if (destination) {
      await destination.write(CSV_MARK);
      return await response.body.pipeTo(destination);
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(await spreadsheetBlob(await response.blob(), 'metrics.csv'));
    link.download = `activity-metrics-${id}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } catch (error) {
    if (destination && !destination.locked) await destination.abort().catch(() => {});
    throw error;
  }
}

function deskLogLevel(line) {
  let level;
  if(line.trimStart().startsWith('{')) {
    try {
      const event=JSON.parse(line);
      level=event.level ?? event.levelname ?? event.severity;
    } catch { /* Incomplete JSON and plain output remain searchable. */ }
  } else {
    level=line.match(/^\s*(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[^\s]*\s+)?\[?(TRACE|DEBUG|INFO|WARN(?:ING)?|ERROR|CRITICAL|FATAL)\b/i)?.[1];
  }
  const upper=String(level??'').toUpperCase();
  return ({WARNING:'WARN',CRITICAL:'FATAL'})[upper] || upper;
}

function filteredDeskLogs() {
  const search=deskLog.query.trim().toLowerCase();
  return deskLog.rows.filter(group=>!deskLog.instance || group.instanceId===deskLog.instance)
    .map(group=>({...group,lines:group.lines.filter(line=>
      (!deskLog.level || deskLogLevel(line)===deskLog.level) && (!search || line.toLowerCase().includes(search)))}))
    .filter(group=>group.lines.length);
}

function deskLogView(item, rows) {
  if(deskLog.deployment!==item.id) Object.assign(deskLog,{deployment:item.id,query:'',level:'',instance:'',limit:400});
  deskLog.rows=(rows || []).map(group=>({instanceId:String(group.instanceId||'runtime'),lines:(group.lines||[]).map(String)}));
  if(!deskLog.rows.some(group=>group.instanceId===deskLog.instance)) deskLog.instance='';
  return `<div class="desk-log-controls">
    <label>Search log text<input id="deskLogSearch" type="search" value="${esc(deskLog.query)}" maxlength="160"></label>
    <label>Instance<select id="deskLogInstance"><option value="">All instances</option>${[...new Set(deskLog.rows.map(group=>group.instanceId))].map(id=>`<option value="${esc(id)}" ${deskLog.instance===id?'selected':''}>${esc(id)}</option>`).join('')}</select></label>
    <label>Level<select id="deskLogLevel"><option value="">All levels</option>${deskLogLevels.map(level=>`<option ${deskLog.level===level?'selected':''}>${level}</option>`).join('')}</select></label>
    <label>Recent lines per instance<select id="deskLogLimit">${[100,400,1000,2000].map(count=>`<option ${deskLog.limit===count?'selected':''}>${count}</option>`).join('')}</select></label>
    <button data-desk-refresh-tab>Refresh logs</button><button data-desk-export-logs>Download matching logs</button>
  </div><p class="desk-help" id="deskLogCount" role="status"></p><div id="deskLogResults"></div>`;
}

function renderDeskLogs() {
  const groups=filteredDeskLogs();
  const count=groups.reduce((total,group)=>total+group.lines.length,0);
  const loaded=deskLog.rows.reduce((total,group)=>total+group.lines.length,0);
  q('#deskLogCount').textContent=`${count} of ${loaded} loaded lines shown`;
  q('[data-desk-export-logs]').disabled=!count;
  q('#deskLogResults').innerHTML=groups.map(group=>`<section class="desk-log"><b>${esc(group.instanceId)}</b><pre tabindex="0" aria-label="${esc(group.instanceId)} log lines">${esc(group.lines.join('\n'))}</pre></section>`).join('')
    || (loaded ? deskEmpty('No matching log lines','Change the text, instance or level filter.')
      : deskEmpty('No runtime logs reported','Local logs appear after an instance starts. Remote agents must report logs to the Control Plane.'));
}

function downloadDeskLogs() {
  const text=filteredDeskLogs().map(group=>`[${group.instanceId}]\n${group.lines.join('\n')}`).join('\n\n');
  if(!text) return;
  const url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
  const link=document.createElement('a');
  link.href=url;
  link.download=`mina-runtime-${desk.selected}.log`;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function deskHealthDetails(health) {
  const sources = {'runtime-heartbeat':'Runtime heartbeat', process:'Worker process',
    'agent-report':'Data-plane report', 'kubernetes-readiness':'Kubernetes readiness'};
  const checks = (health.checks || []).map(check => `<div class="desk-health-row">
    <span><b>${esc(check.instanceId)}</b><small>${esc(sources[check.source] || 'Unknown signal')}</small></span>
    ${status(check.status)}<time>${check.lastSignalAt ? deskTime(check.lastSignalAt) : '—'}</time></div>`).join('');
  const history = (health.history || []).slice().reverse().map(event => `<div class="desk-health-row">
    <span>${esc(event.message || 'Health status changed')}</span>
    ${status(event.status)}<time>${deskTime(event.observedAt)}</time></div>`).join('');
  return `<div class="desk-detail-grid desk-health-details">
    <div><small>Signal</small><b>${esc(sources[health.source] || '—')}</b></div>
    <div><small>Last signal check</small><b>${deskTime(health.checkedAt)}</b></div>
    <div><small>Last scheduled check</small><b>${deskTime(health.sampledAt)}</b></div>
    <div><small>Check interval</small><b>${health.intervalSeconds ? `${esc(health.intervalSeconds)} s` : '—'}</b></div>
  </div>
  <button data-desk-refresh-tab>Refresh health</button>
  ${checks ? `<details class="desk-health-details"><summary>Instance health checks</summary>${checks}</details>` : ''}
  <details class="desk-health-details"><summary>Health status history</summary>${history || '<p>No scheduled health checks recorded yet.</p>'}</details>`;
}

function deskLookupEditor(item, model) {
  const inactive=Object.keys(model.tables).filter(name=>!model.names.includes(name) && Object.keys(model.tables[name]).length);
  const retained=inactive.length ? `<p class="desk-help">Retained for other versions · ${esc(inactive.join(', '))}</p>` : '';
  if (!model.names.length) return retained + deskEmpty('No editable lookup tables', 'Deploy a package built with runtime lookup support and project tables. Library and activity-local tables are read-only here.');
  return retained + `<p class="desk-help">Runtime overrides · ${esc(item.environment)} · Revision ${esc(model.revision)}. Changes take priority over packaged entries for new jobs after worker synchronization. Removing an override restores the packaged behavior.</p>
    <label>Lookup table<select id="lookupTable">${model.names.map(name=>`<option>${esc(name)}</option>`).join('')}</select></label>
    <div id="lookupRows"></div>
    ${deskCanWrite() && item.state!=='UNDEPLOYED' ? `<form id="lookupForm">
      <label>Key<input required maxlength="1024" id="lookupKey" placeholder="US"></label>
      <label>Value type<select id="lookupType"><option>Text</option><option>Number</option><option>Boolean</option></select></label>
      <label>Value<input id="lookupValue" placeholder="United States"></label>
      <div class="desk-form-actions"><button class="primary" type="submit">Add override</button>
      <button type="reset">Clear</button></div></form>` : ''}
    <button data-desk-refresh-tab>Refresh</button>`;
}

function deskBindLookups(id, model) {
  const select=q('#lookupTable'), form=q('#lookupForm');
  if (!select) return;
  const rows=q('#lookupRows');
  let editing=false;
  async function save(action,key,value) {
    const table=select.value;
    if (!confirm(`${action} override for ${table} / ${key} in ${model.environment}?`)) return;
    try {
      await api(`/api/deployments/${deskId(id)}/lookup-tables`,{method:'PUT',headers:{'content-type':'application/json'},
        body:JSON.stringify({environment:model.environment,packageId:model.packageId,revision:model.revision,table,key,value,action})});
      toast('Lookup override saved. New jobs use it after synchronization.');
      if (desk.selected===id && desk.tab==='lookups') {
        await deskInspect(id);
        const current=q('#lookupTable');
        if (current) { current.value=table; current.onchange(); }
      }
    } catch(error) {toast(error.message,true);}
  }
  if (form) {
    form.onreset=()=>{editing=false;q('#lookupKey').readOnly=false;form.querySelector('[type=submit]').textContent='Add override';};
    form.onsubmit=event=>{
      event.preventDefault();
      const key=q('#lookupKey').value, type=q('#lookupType').value, raw=q('#lookupValue').value;
      if (!key.trim()) return toast('Provide a nonblank key.',true);
      if (type==='Number' && (!raw.trim() || !Number.isFinite(Number(raw)) ||
          (Number.isInteger(Number(raw)) && !Number.isSafeInteger(Number(raw))))) return toast('Enter a finite number. Use text for large IDs.',true);
      if (type==='Boolean' && !/^(true|false)$/i.test(raw)) return toast('Use true or false.',true);
      void save(editing?'update':'add',key,type==='Boolean'?raw.toLowerCase()==='true':type==='Number'?Number(raw):raw);
    };
  }
  select.onchange=()=>{
    form?.reset();
    const entries=Object.entries(model.tables[select.value]||{});
    rows.innerHTML=entries.length ? entries.map(([key,value],i)=>`<div><code>${esc(key)}</code><span>${esc(JSON.stringify(value))}</span>
      ${form?`<button data-edit="${i}">Edit</button><button data-remove="${i}">Remove</button>`:''}</div>`).join('') : '<p>No runtime overrides for this table.</p>';
    rows.onclick=event=>{
      const button=event.target.closest('button');
      if (!button || !form) return;
      const [key,value]=entries[Number(button.dataset.edit ?? button.dataset.remove)];
      if (button.hasAttribute('data-remove')) return void save('remove',key);
      editing=true;
      q('#lookupKey').value=key;q('#lookupKey').readOnly=true;
      q('#lookupType').value=typeof value==='boolean'?'Boolean':typeof value==='number'?'Number':'Text';
      q('#lookupValue').value=String(value);
      form.querySelector('[type=submit]').textContent='Update override';
      q('#lookupValue').focus();
    };
  };
  select.onchange();
}

function deskInspectorBody(item, extra) {
  const tabs = [['overview','Overview'],['configuration','Configuration'],['lookups','Lookup tables'],['starters','Starter tasks'],['logs','Logs'],['metrics','Metrics'],['revisions','History']];
  const pkg = state.applications.find(value => value.packageId === item.packageId && value.teamId === item.teamId);
  const starters = pkg?.starterTaskIds || [];
  let body = '';
  if (desk.tab === 'overview') {
    const health = extra.health || item.health || {};
    body = `<div class="desk-health-banner"><span class="desk-health-symbol ${esc((health.status||'unknown').toLowerCase())}">${deskIcon(item.state)}</span><span><small>APPLICATION HEALTH</small><b>${esc(health.status||'Awaiting report')}</b><em>${esc(health.message||item.message||'No health report yet')}</em></span></div>${deskLost(item).map(row=>`<div class="desk-alert desk-lost-detail"><b>${esc(deskLostText(row))}</b><small>since ${esc(fmt(row.since))}${row.instances>1?` · ${esc(row.instances)} instances`:''}. The starter tries again by itself. Check that its server is running and reachable from the machine.</small></div>`).join('')}<div class="desk-detail-grid"><div><small>Environment</small><b>${esc(item.environment)}</b></div><div><small>Data plane</small><b>${esc(planeName(item.dataPlaneId||item.machine))}</b></div><div><small>Namespace</small><b>${esc(item.namespace||'default')}</b></div><div><small>Instances</small><b>${(item.instances||[]).length} / ${esc(item.desiredInstances||1)}</b></div><div><small>Package</small><b>${esc(item.packageId)}</b></div><div><small>Last change</small><b>${deskTime(item.updatedAt)}</b></div></div><h4>Runtime instances</h4>${(item.instances||[]).map(instance=>`<div class="desk-instance"><span class="desk-status-dot ${esc((instance.state||'unknown').toLowerCase())}"></span><b>${esc(instance.id)}</b>${status(instance.state)}<small>${esc(instance.pid||'Remote')}</small></div>`).join('')||deskEmpty('No instances reported', 'Start the deployment or wait for the data-plane agent.')}${item.lastError?`<div class="desk-alert">${esc(item.lastError)}</div>`:''}`;
    body += deskHealthDetails(health);
    body += `<button data-fleet-worker-deployment="${esc(item.id)}">View PIDs and threads</button>`;
    body += '<h4>Administration tools</h4><div class="desk-tool-grid"><button data-desk-tool="compare">Compare configuration</button><button data-desk-tool="backup">Download backup</button><button data-desk-tool="restore">Restore backup</button><button data-desk-tool="actions">More actions</button></div>';
  } else if (desk.tab === 'lookups') {
    body = deskLookupEditor(item,extra.lookups);
  } else if (desk.tab === 'configuration') {
    const choices = pkg?.environments || [item.environment];
    const local = (item.dataPlaneId || item.machine) === 'localhost';
    // Packages without an applicationId are unrelated applications, not versions of this one.
    const versions = item.applicationId ? state.applications.filter(value => value.teamId === item.teamId && value.applicationId === item.applicationId && value.target === item.target && value.packageId !== item.packageId) : [];
    body = `<p class="desk-help">Changes are validated by the Control Plane. Secret values are write-only.</p><label>Environment<select id="deskConfigEnvironment">${choices.map(env=>`<option value="${esc(env)}" ${item.environment===env?'selected':''}>${esc(env)}</option>`).join('')}</select></label><label>Desired instances<input id="deskConfigInstances" type="number" min="1" max="100" value="${esc(item.desiredInstances||1)}"></label><label class="desk-check"><input id="deskConfigHealth" type="checkbox" ${item.healthCheckEnabled!==false?'checked':''}> Enable health checks</label><label>Update secrets (JSON object; leave empty to keep current values)<textarea id="deskConfigSecrets" rows="4" data-environment="${esc(item.environment)}" data-known="${esc(JSON.stringify((item.secrets||[]).map(secret=>secret.name)))}" placeholder='{"KEY":"new value"}'></textarea></label><div class="desk-secret-list"><small>REQUIRED SECRETS</small>${(item.secrets||[]).map(secret=>`<span>${esc(secret.name)} ${status(secret.configured?'CONFIGURED':'MISSING')}</span>`).join('')||'<em>No required secrets</em>'}</div>${(item.secretsForOtherVersions||[]).length?`<div class="desk-secret-list"><small>STORED FOR ANOTHER VERSION, NOT USED NOW</small>${item.secretsForOtherVersions.map(name=>`<span>${esc(name)}</span>`).join('')}</div>`:''}<p class="desk-help">A secret that only a newer uploaded version needs can be entered here before the upgrade.</p><div class="desk-form-actions"><button data-desk-config="save">Save</button><button class="primary" data-desk-config="redeploy">Save & redeploy</button></div>`;
    if (local) body += `<h4>Worker recovery and rolling deployment</h4><label class="desk-check"><input id="deskConfigRestart" type="checkbox" ${item.restartOnFailure?'checked':''}> Restart exited workers automatically</label>${item.state==='RUNNING'?
      `<label>Package for rolling redeploy<select id="deskConfigPackage"><option value="">Current version (${esc(item.packageId)})</option>${versions.map(version=>`<option value="${esc(version.packageId)}">${esc(version.packageId)}</option>`).join('')}</select></label><p class="desk-help">Replace one worker at a time and restore the previous configuration if a replacement fails its startup checks.</p><button data-desk-config="rolling" ${item.configurationPending?'disabled':''}>Rolling redeploy</button>`:''}`;
  } else if (desk.tab === 'starters') {
    body = `<p class="desk-help">Start or stop an event source while the other starter tasks keep running.</p>${starters.map(id=>{const task=(pkg?.taskInventory||[]).find(value=>value.id===id);const running=(item.starterStates||{})[id]!=='STOPPED';return `<div class="desk-starter"><span><b>${esc(task?.name||id)}</b><small>${esc(id)}</small></span>${status(running?'STARTED':'STOPPED')}${deskLost(item).filter(row=>row.taskId===id).map(row=>`<small class="desk-lost-line">No connection for ${row.atLeast?'at least ':''}${esc(deskDuration(row.seconds))}</small>`).join('')}<button data-desk-starter="${running?'stop':'start'}" data-task="${esc(id)}">${running?'Stop':'Start'}</button></div>`}).join('')||deskEmpty('No starters listed', 'The uploaded package did not include starter-task metadata.')}`;
  } else if (desk.tab === 'logs') {
    body = deskLogView(item, extra.logs);
  } else if (desk.tab === 'metrics') {
    body = deskMetricsBody(extra.metrics);
  } else {
    const revisions = extra.revisions || [], ran = revisionStates(revisions);
    body = `<p class="desk-help">Configuration and lifecycle changes recorded by the Control Plane.${revisions.length>100?` Showing the latest 100 of ${revisions.length} revisions.`:''}</p>${revisions.slice(0,100).map(revision=>`<div class="desk-revision"><span><b>Revision ${esc(revision.revision)}</b><small>${esc(revision.action)} · ${deskTime(revision.time)}</small>${ran[revision.revision]?`<small>${esc(ran[revision.revision])}</small>`:''}</span><button data-desk-revert="${esc(revision.revision)}">Revert</button></div>`).join('')||deskEmpty('No revisions yet', 'Changes will be recorded here.')}`;
  }
  return `<div class="desk-inspector-head"><small>APPLICATION / ${esc(item.environment||'')}</small><button class="desk-close" data-desk-close aria-label="Close inspector">×</button><h2>${esc(item.application)}</h2><p>${esc(item.packageId)} · ${esc(teamName(item.teamId))}</p><div class="desk-inspector-status">${status(item.state)} ${status(item.health?.status||'PENDING')}</div></div><div class="desk-command-bar">${item.state!=='RUNNING'&&deskActionAllowed('start',item.state)?'<button class="primary" data-desk-action="start">▶ Start</button>':''}${deskActionAllowed('stop',item.state)?'<button data-desk-action="stop">■ Stop</button>':''}${item.state==='RUNNING'?'<button data-desk-action="restart">↻ Restart</button>':''}${item.state==='UNDEPLOYED'?'<button class="danger" data-desk-delete>Delete record</button>':deskActionAllowed('undeploy',item.state)?'<button class="danger" data-desk-action="undeploy">Undeploy</button>':'<button class="danger" data-desk-action="undeploy" disabled title="Stop the deployment before undeploying it">Undeploy</button>'}</div><div class="desk-inspector-tabs">${tabs.map(([id,title])=>`<button data-desk-tab="${id}" class="${desk.tab===id?'active':''}">${title}</button>`).join('')}</div><div class="desk-inspector-content">${body}</div>`;
}

async function deskInspect(id) {
  desk.selected = id;
  const serial = ++desk.serial;
  const target = q('#deskInspector');
  if (!target) return;
  target.innerHTML = '<div class="desk-loading">Loading application…</div>';
  try {
    const item = await api(`/api/deployments/${deskId(id)}`);
    const extra = {};
    if (desk.tab === 'overview') extra.health = await api(`/api/deployments/${deskId(id)}/health?history=true`);
    if (desk.tab === 'logs') {
      const limit=deskLog.deployment===id?deskLog.limit:400;
      extra.logs=await api(`/api/deployments/${deskId(id)}/logs?lines=${limit}`);
    }
    if (desk.tab === 'lookups') extra.lookups = await api(`/api/deployments/${deskId(id)}/lookup-tables`);
    if (desk.tab === 'metrics') extra.metrics = await api(`/api/deployments/${deskId(id)}/activity-metrics?${deskMetricsQuery()}`);
    if (desk.tab === 'revisions') extra.revisions = await api(`/api/revisions/deployment/${deskId(id)}`);
    if (serial !== desk.serial || desk.selected !== id || state.view !== 'applications') return;
    target.innerHTML = deskInspectorBody(item, extra);
    if (desk.tab==='lookups') deskBindLookups(id,extra.lookups);
    if(desk.tab==='logs') {
      q('#deskLogSearch').oninput=event=>{deskLog.query=event.target.value;renderDeskLogs();};
      q('#deskLogLevel').onchange=event=>{deskLog.level=event.target.value;renderDeskLogs();};
      q('#deskLogInstance').onchange=event=>{deskLog.instance=event.target.value;renderDeskLogs();};
      q('#deskLogLimit').onchange=event=>{deskLog.limit=Number(event.target.value);void deskInspect(id);};
      renderDeskLogs();
    }
    if (!deskCanWrite()) {
      for (const button of target.querySelectorAll('[data-desk-action], [data-desk-delete], [data-desk-config], [data-desk-starter], [data-desk-revert], [data-desk-tool]')) button.hidden = true;
    }
    deskRenderList();
  } catch (error) {
    if (serial === desk.serial) target.innerHTML = `<div class="desk-alert">${esc(error.message)}</div>`;
  }
}

async function deskSaveConfig(action) {
  const id = desk.selected;
  const redeploy = action !== 'save';
  const rolling = action === 'rolling';
  const buttons = [...document.querySelectorAll('[data-desk-config]')].filter(button => !button.disabled);
  buttons.forEach(button => { button.disabled = true; });
  try {
    const raw = q('#deskConfigSecrets').value.trim();
    const secrets = raw ? JSON.parse(raw) : {};
    if (!secrets || Array.isArray(secrets) || typeof secrets !== 'object') throw Error('Secrets must be a JSON object');
    const box = q('#deskConfigSecrets');
    if (!rolling && box.dataset.known && q('#deskConfigEnvironment').value === box.dataset.environment) {
      // Names that the running version does not know are for a newer version: stored first, without a restart.
      const known = JSON.parse(box.dataset.known), values = {};
      for (const name of Object.keys(secrets)) if (!known.includes(name)) {values[name] = secrets[name];delete secrets[name]}
      if (Object.keys(values).length) await api(`/api/deployments/${deskId(id)}/secrets`, {method:'PUT', headers:{'content-type':'application/json'}, body:JSON.stringify({values})});
    }
    const item = await api(`/api/deployments/${deskId(id)}/configuration`, {method:'PUT', headers:{'content-type':'application/json'}, body:JSON.stringify({environment:q('#deskConfigEnvironment').value,instances:Number(q('#deskConfigInstances').value),healthCheckEnabled:q('#deskConfigHealth').checked,restartOnFailure:q('#deskConfigRestart')?.checked,packageId:rolling?q('#deskConfigPackage')?.value||null:null,secrets,redeploy,rolling})});
    toast(item.message || 'Configuration saved');
    await load();
  } catch (error) {toast(error.message,true)} finally {buttons.forEach(button => { button.disabled = false; });}
}

async function deskStarter(action, task) {
  try {
    await api(`/api/deployments/${deskId(desk.selected)}/starters/${deskId(task)}/${action}`, {method:'POST'});
    toast(`Starter ${action} requested`);
    await load();
  } catch (error) {toast(error.message,true)}
}

async function deskDelete() {
  if (!desk.selected || !confirm('Permanently delete this undeployed application record?')) return;
  try {
    await api(`/api/deployments/${deskId(desk.selected)}`, {method:'DELETE'});
    desk.selected = null;
    toast('Deployment record deleted');
    await load();
  } catch (error) {toast(error.message,true)}
}

function deskSparkline(samples, field) {
  const values = samples.map(sample=>sample[field]).filter(value=>Number.isFinite(Number(value)));
  if (!values.length) return '<span class="desk-no-history">Awaiting samples</span>';
  const points = values.map((value,index)=>`${Math.round(index*100/Math.max(values.length-1,1))},${Math.round(35-Number(value)*.3)}`).join(' ');
  return `<svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img" aria-label="${esc(field)} trend"><polyline points="${points}"/></svg>`;
}

// A second click while the request runs does nothing.
async function deskOnce(button, run) {
  if (button.disabled) return;
  button.disabled = true;
  try { await run(); } finally { button.disabled = false; }
}

async function deskCreateAlert() {
  try {
    const type = q('#deskAlertType').value;
    const payload = {name:q('#deskAlertName').value.trim()||type, type, threshold:Number(q('#deskAlertThreshold').value), metric:q('#deskAlertMetric').value, dataPlaneId:q('#deskAlertPlane').value};
    await api('/api/alerts', {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)});
    toast('Alert rule created');
    q('#deskAlertName').value = '';
    renderControlDeskTelemetry();
  } catch (error) {toast(error.message,true)}
}

async function deskDeleteAlert(id) {
  if (!confirm('Delete this alert rule?')) return;
  try {await api(`/api/alerts/${deskId(id)}`, {method:'DELETE'});toast('Alert rule deleted');renderControlDeskTelemetry()}
  catch (error) {toast(error.message,true)}
}

async function renderControlDeskTelemetry() {
  const token = ++desk.serial;
  const o = state.observability || {}, summary = o.summary || {};
  setStats([metric(summary.runningInstances||0,'RUNNING INSTANCES'),metric(summary.deployments||0,'DEPLOYMENTS'),metric(summary.requestCount||0,'API REQUESTS'),metric(`${summary.errorRate||0}%`,'REQUEST ERROR RATE')]);
  q('#pageActions').innerHTML = `<button id="deskTelemetryRefresh">Refresh telemetry</button><label class="realtime-toggle"><input id="deskTelemetryLive" type="checkbox" ${state.telemetryStatic?'':'checked'}> Live refresh <small>${state.telemetryStatic?'off':'every 10 seconds'}</small></label>`;
  q('#deskTelemetryRefresh').onclick = () => refreshTelemetry();
  q('#deskTelemetryLive').onchange = event => { setTelemetryLive(event.target.checked); event.target.parentElement.querySelector('small').textContent = event.target.checked ? 'every 10 seconds' : 'off'; };
  // The page auto-refreshes every 10 seconds: keep the current view (no loading flash) and the alert-rule draft.
  if (!q('#content .desk-telemetry-head')) q('#content').innerHTML = '<div class="desk-loading">Loading agent telemetry…</div>';
  try {
    const [history, metrics, alerts] = await Promise.all([api('/api/operator/telemetry-history?limit=120'), api('/api/operator/metrics'), api('/api/alerts')]);
    if (token !== desk.serial || state.view !== 'observability') return;
    const hosts = (o.dataPlanes||[]).map(plane=>{
      const system = plane.telemetry?.system || plane, samples = history?.[plane.id] || [];
      return `<article class="desk-host"><div class="desk-host-title"><span><small>DATA PLANE</small><b>${esc(plane.name)}</b></span>${status(plane.status)}</div><p>${esc(plane.id)} · heartbeat ${deskTime(plane.lastHeartbeat)}</p><div class="desk-host-metrics">${[['cpuPercent','CPU'],['memoryPercent','Memory'],['diskPercent','Disk']].map(([field,label])=>`<div><small>${label}</small><b>${esc(deskValue(system[field]))}${system[field]==null?'':'%'}</b>${deskSparkline(samples,field)}</div>`).join('')}</div><button data-desk-plane="${esc(plane.id)}">Inspect data plane →</button></article>`;
    }).join('') || deskEmpty('No agent telemetry', 'Connect a data-plane agent to populate host metrics.');
    const taskRows = (metrics?.tasks||[]).map(item=>`<div class="desk-exec-row"><span><b>${esc(item.name)}</b><small>${esc(item.total)} executions</small></span><div class="desk-mini-bar"><i style="width:${item.total?Math.round(Number(item.completed||0)/Number(item.total)*100):0}%"></i></div><em>${esc(item.failed||0)} failed</em></div>`).join('') || deskEmpty('No execution events', 'Task telemetry appears after agents report execution outcomes.');
    const errors = (o.requests?.recentErrors||[]).slice().reverse().slice(0,12).map(error=>`<div class="desk-event"><i class="error"></i><span><b>${esc(error.method)} ${esc(error.path)}</b><small>HTTP ${esc(error.status)}</small></span><time>${deskTime(error.time)}</time></div>`).join('') || '<div class="desk-positive">No failed Control Plane requests in this process.</div>';
    const draftIds = ['deskAlertName','deskAlertType','deskAlertMetric','deskAlertPlane','deskAlertThreshold'];
    const draft = q('#content .desk-telemetry-head') ? draftIds.map(id => [id, q(`#${id}`)?.value]) : [];
    const focused = draftIds.includes(document.activeElement?.id) ? document.activeElement.id : '';
    const rules = (alerts||[]).map(alert=>`<div class="desk-alert-rule"><span><b>${esc(alert.name)}</b><small>${esc(alert.type)}${alert.metric?` · ${esc(alert.metric)}`:''}${alert.dataPlaneId?` · ${esc(planeName(alert.dataPlaneId))}`:''}</small></span><span>${status(alert.state)}<small>${alert.value==null?'No data':`${esc(alert.value)} / ${esc(alert.threshold)}`}</small></span><button data-desk-delete-alert="${esc(alert.id)}" aria-label="Delete ${esc(alert.name)}">×</button></div>`).join('') || deskEmpty('No alert rules', 'Add a rule to watch deployments or host resources.');
    q('#content').innerHTML = `<div class="desk-telemetry-head"><div><small>LIVE SIGNALS</small><h2>Runtime and platform telemetry</h2><p>Agent-reported host metrics, task execution counts, and Control Plane request failures. Missing signals are shown as unavailable.</p></div><span>Updated ${deskTime(o.time)}</span></div><div class="desk-host-grid">${hosts}</div><div class="desk-home-grid"><section class="desk-surface"><div class="desk-surface-head"><div><small>EXECUTION</small><h3>Task outcomes</h3></div></div>${taskRows}</section><section class="desk-surface"><div class="desk-surface-head"><div><small>REQUESTS</small><h3>Recent errors</h3></div></div>${errors}</section><section class="desk-surface desk-span"><div class="desk-surface-head"><div><small>ALERTING</small><h3>Operational alert rules</h3></div>${state.session?.teamId==='technology-team'?'<button type="button" data-desk-nav-alerts>Flow alert rules, incidents &amp; channels →</button>':''}</div><p class="desk-alert-note">These host and deployment rules are checked whenever telemetry is read. Error-rate, latency, traffic and certificate rules with notifications and escalation live in Rollouts &amp; alerting → Alerts, which lists these rules too.</p><div class="desk-alert-grid"><div>${rules}</div><div class="desk-alert-form"><h4>Create alert rule</h4><input id="deskAlertName" placeholder="Rule name" aria-label="Alert rule name"><select id="deskAlertType" aria-label="Alert type"><option value="failed-deployment">Failed deployments</option><option value="offline-data-plane">Offline data planes</option><option value="unhealthy-application">Unhealthy applications</option><option value="resource-threshold">Host resource threshold</option></select><select id="deskAlertMetric" aria-label="Resource metric"><option value="cpuPercent">CPU %</option><option value="memoryPercent">Memory %</option><option value="diskPercent">Disk %</option></select><select id="deskAlertPlane" aria-label="Data plane"><option value="">All data planes</option>${state.dataPlanes.map(plane=>`<option value="${esc(plane.id)}">${esc(plane.name)}</option>`).join('')}</select><input id="deskAlertThreshold" type="number" min="1" max="100" value="1" aria-label="Alert threshold"><button class="primary" data-desk-create-alert>Create rule</button><p>Resource rules evaluate the highest reported value; missing telemetry remains NO DATA.</p></div></div></section></div>`;
    for (const [id, value] of draft) { const field = q(`#${id}`); if (field && value != null && (field.tagName !== 'SELECT' || [...field.options].some(option => option.value === value))) field.value = value; }
    if (focused) q(`#${focused}`)?.focus();
  } catch (error) {if (token === desk.serial && state.view === 'observability') q('#content').innerHTML = `<div class="desk-alert">${esc(error.message)}</div>`}
}

q('#content').addEventListener('click', async event => {
  const button = event.target.closest('button');
  if (!button) return;
  if (button.dataset.deskNav) return deskNavigate(button.dataset.deskNav);
  if (button.hasAttribute('data-desk-channels')) { if (typeof prod !== 'undefined') prod.tab = 'channels'; return deskNavigate('production'); }
  if (button.dataset.deskPlane) return dataPlaneDetails(button.dataset.deskPlane);
  if (button.dataset.deskSection) {desk.section=button.dataset.deskSection;return renderControlDeskApps()}
  if (button.dataset.deskDeployment) {
    desk.tab = 'overview';
    if (state.view !== 'applications') {
      desk.section = 'deployments';
      desk.selected = button.dataset.deskDeployment;
      return deskNavigate('applications');
    }
    return deskInspect(button.dataset.deskDeployment);
  }
  if (button.dataset.deskPackage === 'delete') {
    button.disabled = true;
    try { await deletePackage(button.dataset.package, button.dataset.team); }
    finally { button.disabled = false; }
    return;
  }
  if (button.dataset.deskPackage) return button.dataset.deskPackage==='deploy'?openDeploy(button.dataset.package,button.dataset.team):packageDetails(button.dataset.package,button.dataset.team);
  if (button.hasAttribute('data-desk-close')) {desk.selected=null;desk.serial++;q('#deskInspector').innerHTML=deskEmpty('Select an application','Inspect and operate a deployment here.');return deskRenderList()}
  if (button.dataset.deskTab) {desk.tab=button.dataset.deskTab;return deskInspect(desk.selected)}
  if (button.hasAttribute('data-desk-metrics-toggle') || button.hasAttribute('data-desk-metrics-report') || button.hasAttribute('data-desk-metrics-csv')) {
    desk.metricsStart = q('#deskMetricsStart').value;
    desk.metricsEnd = q('#deskMetricsEnd').value;
    if (desk.metricsStart && desk.metricsEnd && desk.metricsStart > desk.metricsEnd) return toast('Start date must be on or before end date', true);
    const id = desk.selected;
    button.disabled = true;
    try {
      if (button.hasAttribute('data-desk-metrics-csv')) return await deskExportMetrics(id);
      if (button.hasAttribute('data-desk-metrics-toggle')) {
        await api(`/api/deployments/${deskId(id)}/activity-metrics`, {method:'PUT', headers:{'content-type':'application/json'}, body:JSON.stringify({enabled:button.dataset.deskMetricsToggle==='true'})});
      }
      if (desk.selected === id && desk.tab === 'metrics') await deskInspect(id);
    } catch (error) {
      if (error.name !== 'AbortError') toast(error.message, true);
    } finally { button.disabled = false; }
    return;
  }
  if (button.dataset.deskAction) return lifecycle(desk.selected,button.dataset.deskAction);
  if (button.dataset.deskConfig) return deskSaveConfig(button.dataset.deskConfig);
  if (button.dataset.deskStarter) return deskOnce(button, () => deskStarter(button.dataset.deskStarter,button.dataset.task));
  if (button.hasAttribute('data-desk-export-logs')) return downloadDeskLogs();
  if (button.hasAttribute('data-desk-refresh-tab')) return deskInspect(desk.selected);
  if (button.hasAttribute('data-desk-delete')) return deskDelete();
  if (button.dataset.deskTool) {
    if (button.dataset.deskTool === 'compare') return compareDeployment(desk.selected);
    if (button.dataset.deskTool === 'backup') return downloadBackup(desk.selected);
    if (button.dataset.deskTool === 'restore') return restoreBackup(desk.selected);
    return applicationActions(desk.selected);
  }
  if (button.dataset.deskRevert) return revertDeployment(desk.selected,button.dataset.deskRevert);
  if (button.hasAttribute('data-desk-create-alert')) return deskOnce(button, deskCreateAlert);
  if (button.hasAttribute('data-desk-nav-alerts')) { if (typeof prod !== 'undefined') prod.tab = 'alerts'; return q('#nav [data-view="production"]')?.click(); }
  if (button.dataset.deskDeleteAlert) return deskDeleteAlert(button.dataset.deskDeleteAlert);
});

renderHome = renderControlDeskHome;
renderApplications = renderControlDeskApps;
renderObservability = renderControlDeskTelemetry;
