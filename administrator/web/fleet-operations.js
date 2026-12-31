const fleet = {workerDeployment:'', sort:'application', serial:0};
const fleetList = value => value.split(',').map(item=>item.trim()).filter(Boolean);
const fleetPercent = value => Number.isFinite(value) ? `${value}%` : '—';
const fleetMemory = bytes => Number.isFinite(bytes) ? `${(bytes/1048576).toFixed(1)} MiB` : '—';

function workerStats(worker) {
  return `<dl><dt>PID</dt><dd>${esc(worker.pid ?? '—')}</dd>${worker.childPids?.length?`<dt>Child PIDs</dt><dd>${esc(worker.childPids.join(', '))}</dd>`:''}<dt>Average CPU</dt><dd>${esc(fleetPercent(worker.averageCpuPercent))}</dd><dt>Resident memory</dt><dd>${esc(fleetMemory(worker.rssBytes))}</dd><dt>Threads</dt><dd>${esc(worker.threadCount ?? '—')}</dd></dl>`;
}

function workerThreads(worker) {
  if (!(worker.threads?.length)) return '';
  return `<details><summary>Thread IDs and CPU time</summary><ul class="fleet-threads">${worker.threads.map(thread=>
    `<li><span>${thread.pid==null?'':`PID ${esc(thread.pid)} · `}Thread ${esc(thread.id)}</span><span>${esc(thread.cpuSeconds)} s</span></li>`).join('')}</ul></details>`;
}

async function renderRuntimeWorkers() {
  action('Refresh workers', renderRuntimeWorkers);
  const serial = ++fleet.serial;
  q('#content').innerHTML = '<p class="notice">Loading managed workers…</p>';
  try {
    const report = (await api('/api/operator/runtime-workers')) || {};
    const deploymentId = fleet.workerDeployment;
    const details = deploymentId ? await api(`/api/operator/runtime-workers?deploymentId=${encodeURIComponent(deploymentId)}`) : null;
    if (state.view !== 'workers' || serial !== fleet.serial) return;
    report.workers = report?.workers || [];
    const liveWorkers = report.workers.filter(worker=>worker.state==='RUNNING');
    setStats([metric(liveWorkers.length,'RUNNING WORKERS'),
      metric(liveWorkers.filter(worker=>worker.pid!=null).length,'REPORTED PIDS'),
      metric(liveWorkers.filter(worker=>worker.threadCount!=null).length,'WORKERS REPORTING THREADS')]);
    const selected = new Map((details?.workers || []).map(worker=>[worker.instanceId,worker]));
    // Two environments of one application have the same name; an application without a worker is not in the report.
    const label = (id, name) => { const item = (state.deployments||[]).find(value=>value.id===id); return item ? `${item.application} · ${item.environment}` : name; };
    const deployments = new Map(report.workers.map(worker=>[worker.deploymentId,label(worker.deploymentId,worker.application)]));
    if (deploymentId && !deployments.has(deploymentId)) deployments.set(deploymentId, label(deploymentId, 'Application that no longer exists'));
    const matching = report.workers.filter(worker=>!deploymentId || worker.deploymentId===deploymentId);
    const usageField = fleet.sort==='cpu' ? 'averageCpuPercent' : 'rssBytes';
    matching.sort((left,right)=>fleet.sort==='application'
      ? String(left.application).localeCompare(String(right.application))
      : (right[usageField] ?? -1) - (left[usageField] ?? -1));
    const page = limitedRows('workers', matching);
    const workerCards = page.rows.map(summary=>{
      const worker = selected.get(summary.instanceId) || summary;
      return `<article class="card fleet-worker"><div class="card-head"><div><b>${esc(worker.application)}</b><small>${esc(planeName(worker.machine))} · ${esc(worker.instanceId)}</small></div>${status(worker.state)}</div>
       ${workerStats(worker)}${workerThreads(worker)}
       ${worker.canKill ? `<button class="danger" data-fleet-kill="${esc(worker.instanceId)}" data-deployment="${esc(worker.deploymentId)}" data-pid="${esc(worker.pid)}" data-started="${esc(worker.startedAt)}">Kill worker</button>` : ''}</article>`;
    }).join('');
    q('#content').innerHTML = (report.controlPlane ? panel('Control Plane service','Process and thread usage',
      `<div class="fleet-content">${workerStats(report.controlPlane)}${workerThreads(report.controlPlane)}</div>`) : '') +
      panel('Managed runtime workers','Select a deployment to see individual thread IDs where the host reports them.',
      `<div class="fleet-content fleet-filters"><label>Deployment <select id="fleetWorkerDeployment"><option value="">All deployments</option>${[...deployments].map(([id,name])=>`<option value="${esc(id)}" ${id===deploymentId?'selected':''}>${esc(name)}</option>`).join('')}</select></label>
      <label>Sort workers <select id="fleetWorkerSort"><option value="application">Application</option><option value="cpu">CPU usage</option><option value="memory">Memory usage</option></select></label>
      ${deploymentId && matching.some(worker=>worker.canKillDeployment)?`<button class="danger" data-fleet-kill-deployment="${esc(deploymentId)}">Kill deployment workers</button>`:''}</div>
      <div class="cards">${workerCards || '<p class="notice">No worker processes reported.</p>'}</div>${page.more}`);
    q('#fleetWorkerDeployment').onchange = event=>{fleet.workerDeployment=event.target.value; void renderRuntimeWorkers();};
    q('#fleetWorkerSort').value=fleet.sort;
    q('#fleetWorkerSort').onchange=event=>{fleet.sort=event.target.value; void renderRuntimeWorkers();};
  } catch (error) {
    if (state.view === 'workers' && serial === fleet.serial) q('#content').innerHTML = `<p class="notice failure">${esc(error.message)}</p>`;
  }
}

async function killFleetWorker(button) {
  const {deployment, fleetKill, pid, started} = button.dataset;
  if (!confirm(`Kill worker ${fleetKill} (PID ${pid})? In-flight jobs in this worker will stop.`)) return;
  button.disabled = true;
  try {
    const expected = new URLSearchParams({expectedPid:pid, expectedStart:started});
    await api(`/api/deployments/${encodeURIComponent(deployment)}/instances/${encodeURIComponent(fleetKill)}/kill?${expected}`,{method:'POST'});
    toast('Worker stopped');
    await load();
  } catch (error) { toast(error.message,true); await renderRuntimeWorkers(); }
  finally { button.disabled = false; }
}

function openMachineForm(machine) {
  const form = q('#dataPlaneForm');
  form.reset();
  form.dataset.edit = machine?.id || '';
  q('#dataPlaneDialog h2').textContent = machine ? 'Configure machine' : 'Add machine';
  q('#planeId').value = machine?.id || '';
  q('#planeId').readOnly = Boolean(machine);
  q('#planeName').value = machine?.name || '';
  q('#planeType').value = machine?.type || 'agent';
  q('#planeType').disabled = machine?.id === 'localhost';
  q('#planeHost').value = machine?.host || '';
  q('#planeRegion').value = machine?.region || 'local';
  q('#planeNamespaces').value = (machine?.namespaces || ['default']).join(', ');
  q('#planeEnvironments').value = (machine?.environments || []).join(', ');
  q('#planeTags').value = (machine?.tags || []).join(', ');
  q('#planeCapacity').value = machine?.capacity || 20;
  q('#planeAccept').checked = machine?.acceptDeployments !== false;
  q('#planeProvision').closest('label').hidden = Boolean(machine);
  form.querySelector('button.primary').textContent = machine ? 'Save machine' : 'Add machine';
  q('#dataPlaneDialog').showModal();
}

async function saveFleetMachine(event) {
  event.preventDefault();
  const id = event.currentTarget.dataset.edit;
  const payload = {...(state.dataPlanes.find(machine=>machine.id===id) || {}), id:q('#planeId').value || null,
    name:q('#planeName').value, type:q('#planeType').value, host:q('#planeHost').value, region:q('#planeRegion').value,
    namespaces:fleetList(q('#planeNamespaces').value), environments:fleetList(q('#planeEnvironments').value),
    tags:fleetList(q('#planeTags').value), capacity:Number(q('#planeCapacity').value),
    acceptDeployments:q('#planeAccept').checked, provisionRuntime:!id && q('#planeProvision').checked};
  const button=event.submitter;
  if(button) button.disabled=true;
  try {
    const machine = await api(id ? `/api/data-planes/${encodeURIComponent(id)}` : '/api/data-planes',
      {method:id?'PUT':'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)});
    q('#dataPlaneDialog').close();
    if(machine.agentKey) showFleetAgentKey(machine);
    toast(id ? 'Machine settings saved' : 'Machine registered');
    await load();
  } catch(error) { toast(error.message,true); }
  finally { if(button) button.disabled=false; }
}

function showFleetAgentKey(machine) {
  showTeamKey(`Machine ${machine.id} · enter the key under [data-plane] agent_key on this host`, machine.agentKey);
  q('#teamKeyDialog h2').textContent='Machine agent key';
}

function renderFleetMachines() {
  const machines=state.dataPlanes;
  setStats([metric(`${machines.filter(machine=>machine.status==='ONLINE').length}/${machines.length}`,'MACHINES ONLINE'),
    metric(machines.filter(machine=>machine.status==='ONLINE' && machine.acceptDeployments!==false)
      .reduce((total,machine)=>total+Number(machine.freeSlots||0),0),'AVAILABLE WORKER SLOTS'),
    metric(machines.reduce((total,machine)=>total+Number(machine.reservedInstances||0),0),'RESERVED WORKER SLOTS')]);
  action('Add machine',()=>openMachineForm());
  const cards=machines.map(machine=>{
    const metrics=machine.telemetry?.system || machine;
    return `<article class="card fleet-worker"><div class="card-head"><div><b>${esc(machine.name)}</b><small>${esc(machine.id)} · ${esc(machine.host||machine.type)}</small></div>${status(machine.status)}</div>
      <dl><dt>Worker slots</dt><dd>${esc(machine.freeSlots)} free / ${esc(machine.capacity)}</dd><dt>CPU</dt><dd>${esc(fleetPercent(metrics.cpuPercent))}</dd>
      <dt>RAM available</dt><dd>${esc(fleetMemory(metrics.memoryAvailableBytes))}</dd><dt>Environments</dt><dd>${esc(machine.environments?.join(', ') || 'All environments')}</dd>
      <dt>New deployments and starts</dt><dd>${machine.acceptDeployments===false?'Paused':'Allowed'}</dd></dl>
      <div class="actions"><button data-fleet-configure="${esc(machine.id)}">Configure</button>${machine.id==='localhost'?'':`<button data-fleet-key="${esc(machine.id)}">Rotate agent key</button>`}</div></article>`;
  }).join('');
  q('#content').innerHTML=panel('Machine network','Register machines and assign runtime namespaces without restarting Control Plane.',`<div class="cards">${cards||'<div class="empty">No machines are registered. Add a machine, then start its remote agent.</div>'}</div>`);
}

async function rotateFleetAgentKey(id) {
  if(!confirm(`Rotate the agent key for ${id}? An agent using the previous scoped key must be updated.`)) return;
  try { showFleetAgentKey(await api(`/api/data-planes/${encodeURIComponent(id)}/agent-key`,{method:'POST'})); }
  catch(error) { toast(error.message,true); }
}

function openTeamApplications(id) {
  state.assetTeam=id;
  ops.team=id;
  ops.environment='';
  ops.health='';
  ops.label='';
  ops.attention=false;
  ops.favorites=false;
  ops.selected.clear();
  ops.page=0;
  desk.section='deployments';
  desk.query='';
  desk.state='ALL';
  desk.plane='ALL';
  desk.selected=null;
  deskNavigate('applications');
}

function renderFleetTeams() {
  const delivery=state.session?.teamKind==='delivery';
  const teams=state.teams.filter(team=>team.kind==='delivery' && team.status==='ACTIVE');
  if(delivery) {
    setStats([metric(state.applications.length,'PACKAGES'),metric(state.deployments.filter(item=>item.state==='RUNNING').length,'RUNNING DEPLOYMENTS')]);
    action('Team applications',()=>openTeamApplications(state.session.teamId));
  } else {
    setStats([metric(teams.length,'DELIVERY TEAMS'),metric(teams.reduce((total,team)=>total+(team.namespaceScopes||[]).length,0),'NAMESPACE ASSIGNMENTS')]);
    action('Provision delivery team',()=>openTeam());
  }
  const cards=teams.map(team=>`<article class="card"><h3>${esc(team.name)}</h3><p>${esc(team.description||team.id)}</p>
    ${tags((team.namespaceScopes||[]).map(scope=>`${planeName(scope.dataPlaneId)} / ${scope.namespace}`))}
    <div class="actions"><button data-fleet-team="${esc(team.id)}">Team applications</button>
    ${delivery?'':`<button data-fleet-team-edit="${esc(team.id)}">Edit machine assignments</button><button data-fleet-team-key="${esc(team.id)}">Access keys</button>`}</div></article>`).join('');
  q('#content').innerHTML=panel(delivery?'Your delivery team':'Delivery teams','Deploy and operate applications in assigned machine namespaces.',`<div class="cards">${cards||'<div class="empty">No active delivery teams.</div>'}</div>`);
}

q('#dataPlaneForm').onsubmit=saveFleetMachine;
pageMeta.workers=['OBSERVE','Runtime workers','Inspect process IDs, threads and resource use for managed deployments.'];
renderDataPlanes=renderFleetMachines;
renderTeams=renderFleetTeams;
const previousFleetRender=render;
render=function(){return state.view==='workers' ? renderRuntimeWorkers() : previousFleetRender();};
q('#content').addEventListener('click', event=>{
  const button=event.target.closest('button');
  if(!button) return;
  const {fleetKill,fleetKillDeployment,fleetConfigure,fleetKey,fleetTeam,fleetTeamEdit,fleetTeamKey,fleetWorkerDeployment}=button.dataset;
  if(fleetKill) void killFleetWorker(button);
  if(fleetKillDeployment) void lifecycle(fleetKillDeployment,'kill');
  if(fleetConfigure) openMachineForm(state.dataPlanes.find(item=>item.id===fleetConfigure));
  if(fleetKey) void rotateFleetAgentKey(fleetKey);
  if(fleetTeam) openTeamApplications(fleetTeam);
  if(fleetTeamEdit) openTeam(state.teams.find(item=>item.id===fleetTeamEdit));
  if(fleetTeamKey) issueTeamToken(fleetTeamKey);
  if(fleetWorkerDeployment) {
    fleet.workerDeployment=fleetWorkerDeployment;
    deskNavigate('workers');
  }
});
