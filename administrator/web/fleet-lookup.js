// Operations desk, third part: which version runs where, and which applications use a setting.
// Adds tabs to operations-desk.js, so it must load after operations-knowledge.js. Every API value
// goes through esc(); the two forms are handled by the submit listener at the end.
OPD_TABS.splice(3,0,['versions','Versions',false],['settings','Find a setting',false]);
const opl={behindOnly:false,name:'',query:'',environment:''};

function oplCell(cell){
  if(!cell)return '<span class="rel-muted">—</span>';
  return `${cell.versions.map(v=>`<b>${esc(v.version)}</b><small>${esc(v.running)} of ${esc(v.deployments)} running</small>`).join('')}${cell.mixed?opdBadge('mixed versions','warning'):''}${cell.behind?`${opdBadge('behind','warning')}<small>${esc(cell.behind)} runs earlier in the pipeline</small>`:''}`;
}
OPD_RENDER.versions=async()=>{
  const data=await api('/api/operations/versions');
  const all=data.applications,late=x=>Object.values(x.environments).some(c=>c.behind),mixed=x=>Object.values(x.environments).some(c=>c.mixed);
  opdStats('versions',[metric(data.total,'APPLICATIONS'),metric(all.filter(late).length,'WAITING TO BE PROMOTED'),metric(all.filter(mixed).length,'MIXED VERSIONS'),metric(all.filter(x=>!x.latestDeployed).length,'NEWEST NOT DEPLOYED')]);
  const words=opl.name.toLowerCase();
  const rows=all.filter(x=>(!opl.behindOnly||late(x)||mixed(x)||!x.latestDeployed)&&(!words||`${x.application} ${relTeam(x.teamId)}`.toLowerCase().includes(words)));
  const filter=`<form class="dlv-filters" data-opl-versions aria-label="Filter versions"><label>Application or team${input('q',opl.name,'search','maxlength="200"')}</label>${checkbox('behind','Only where something differs',opl.behindOnly)}<button type="submit">Filter</button></form>`;
  const body=rows.map(x=>`<tr><td><b>${esc(x.application)}</b><small>${esc(relTeam(x.teamId))}</small></td>${data.environments.map(e=>`<td class="opl-version">${oplCell(x.environments[e])}</td>`).join('')}<td class="opl-version">${x.latest?`<b>${esc(x.latest)}</b>${x.latestDeployed?'':opdBadge('not deployed','warning')}`:'<span class="rel-muted">—</span>'}</td></tr>`);
  const more=data.total>all.length?`<p class="notice opd-notice">Showing the first ${esc(all.length)} of ${esc(data.total)} applications.</p>`:'';
  return panel('Versions','Which version of each application runs in each environment, in the order of your promotion pipeline.',filter+more+relTable(['Application',...data.environments,'Newest uploaded'],body,all.length?'Nothing matches.':'No deployed applications.'),opdButton('Refresh','refresh'));
};
OPD_RENDER.settings=async()=>{
  const data=opl.query?await api('/api/operations/settings'+prodQuery({q:opl.query,environment:opl.environment})):null;
  opdStats('settings',data?[metric(data.applications,'APPLICATIONS'),metric(data.total,'SETTINGS FOUND'),metric(data.searched,'DEPLOYMENTS SEARCHED')]:[]);
  const environments=[...new Set((state.deployments||[]).map(x=>x.environment).filter(Boolean))].sort();
  const filter=`<form class="dlv-filters" data-opl-settings aria-label="Find a setting"><label>Name or value${input('q',opl.query,'search','required minlength="2" maxlength="200" placeholder="db01.example.com"')}</label><label>Environment${select('environment',[['','All'],...environments.map(e=>[e,e])],opl.environment)}</label><button type="submit">Search</button></form>`;
  const body=(data?.results||[]).map(x=>`<tr><td><b>${esc(x.application)}</b><small>${esc(relTeam(x.teamId))} · ${esc(x.packageId)}</small></td><td>${esc(x.environment)}</td><td class="opl-value">${esc(x.key)}</td><td class="opl-value">${x.secret?'<span class="rel-muted">Secret, not shown</span>':esc(x.value)}</td><td>${esc(x.deployments)}</td></tr>`);
  const more=data&&data.total>data.results.length?`<p class="notice opd-notice">Showing the first ${esc(data.results.length)} of ${esc(data.total)}. Add a word to narrow it down.</p>`:'';
  return panel('Find a setting','Which applications use a host, queue or any other environment value, for example before a server moves. Secret values are never shown or searched.',filter+more+(data?relTable(['Application','Environment','Setting','Value','Deployments'],body,'No application uses this.'):'<div class="empty">Enter a host name, queue, path or setting name.</div>'));
};
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-opl-versions]')){event.preventDefault();opl.name=formValue(form,'q');opl.behindOnly=formChecked(form,'behind');opdLoad()}
  else if(form?.matches?.('[data-opl-settings]')){event.preventDefault();opl.query=formValue(form,'q').trim();opl.environment=formValue(form,'environment');opdLoad()}
});
