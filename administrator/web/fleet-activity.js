// Operations desk, fifth part: who did what, applications nobody uses, and the label dialog of the
// application cards. Must load after coming-up.js and before deep-links.js. Every API value goes
// through esc(); the two forms are handled by the submit listener at the end.
OPD_TABS.push(['activity','Activity',false],['unused','Unused applications',false]);
const opa={action:'',actor:'',target:'',outcome:'',teamId:'',since:'',offset:0,limit:100,days:30};
const OPA_REASONS={'not-running':['Not running','warning'],'no-jobs':['No jobs','info'],removed:['Removed','']};
function opaQuery(){const {action,actor,target,outcome,teamId,since}=opa;return {action,actor,target,outcome,teamId,since:prodIso(since)}}

OPD_RENDER.activity=async()=>{
  const data=await api('/api/operations/activity'+prodQuery({...opaQuery(),limit:opa.limit,offset:opa.offset}));
  if(!data.items.length&&data.total&&opa.offset){opa.offset=0;return OPD_RENDER.activity()}
  opdStats('activity',[metric(data.total,'EVENTS')]);
  const teams=relTech()?`<label>Team${select('teamId',[['','All teams'],...(state.teams||[]).map(x=>[x.id,x.name])],opa.teamId)}</label>`:'';
  const filter=`<form class="dlv-filters" data-opa-activity aria-label="Filter the activity"><label>Application or target${input('target',opa.target,'search','maxlength="200"')}</label><label>Action${input('action',opa.action,'search','maxlength="120" placeholder="deployment.stop"')}</label><label>Who${input('actor',opa.actor,'search','maxlength="200"')}</label><label>Result${select('outcome',[['','All'],['success','Success'],['failure','Failure']],opa.outcome)}</label>${teams}<label>From${input('since',opa.since,'datetime-local')}</label><button type="submit">Show</button></form>`;
  const rows=data.items.map(x=>`<tr><td>${esc(fmt(x.time))}</td><td>${esc(x.actor)}<small>${esc(relTeam(x.teamId))}</small></td><td>${esc(x.action)}${x.outcome==='success'?'':` ${opdBadge(x.outcome||'unknown','critical')}`}</td><td class="opl-value">${x.targetName?`<b>${esc(x.targetName)}</b>`:''}<small>${esc(x.target)}</small></td><td class="opl-value">${esc(typeof x.detail==='object'&&x.detail?JSON.stringify(x.detail):x.detail)}</td></tr>`);
  const last=data.offset+data.items.length;
  const pager=data.total>data.items.length?`<nav class="ops-pagination" aria-label="Activity pages">${opdButton('Newer','activity-page','-1','',data.offset?'':'disabled')}<span role="status">${esc(data.offset+1)} to ${esc(last)} of ${esc(data.total)}</span>${opdButton('Older','activity-page','1','',last<data.total?'':'disabled')}</nav>`:'';
  return panel('Activity',relTech()?'Who changed what, newest first.':'Who changed what in your team, newest first.',filter+relTable(['Time','Who','Action','Target','Detail'],rows,'No recorded activity matches.')+pager,opdButton('Download CSV','activity-csv')+opdButton('Refresh','refresh'));
};
OPD_RENDER.unused=async()=>{
  const data=await api('/api/operations/unused'+prodQuery({days:opa.days})),count=reason=>data.items.filter(x=>x.reason===reason).length;
  opdStats('unused',[metric(count('not-running'),'NOT RUNNING'),metric(count('no-jobs'),'WITHOUT JOBS'),metric(count('removed'),'REMOVED RECORDS'),metric(data.notMeasured,'NOT MEASURED')]);
  const filter=`<form class="dlv-filters" data-opa-unused aria-label="Period"><label>Unused for at least${select('days',[[7,'7 days'],[14,'14 days'],[30,'30 days'],[90,'90 days'],[180,'180 days']],opa.days)}</label><button type="submit">Show</button></form>`;
  const rows=data.items.map(x=>`<tr><td><b>${esc(x.application)}</b><small>${esc(relTeam(x.teamId))} · ${esc(x.packageId)}</small></td><td>${esc(x.environment)}<small>${esc(planeName(x.dataPlaneId))}</small></td><td>${opdBadge(...(OPA_REASONS[x.reason]||[x.reason,'']))}<small>${esc(x.detail)}</small></td><td>${esc(x.idleDays)} days<small>since ${esc(fmt(x.since))}</small></td><td>${x.owner?esc(x.owner):'<span class="rel-muted">No owner recorded</span>'}</td><td>${opdButton('Open','unused-open',x.deploymentId,'',`aria-label="Open ${esc(x.application)}"`)}</td></tr>`);
  const note=data.notMeasured?`<p class="notice opd-notice">${esc(data.notMeasured)} running application(s) do not collect activity metrics, so nobody can tell whether they had jobs.</p>`:'';
  const kept=data.days>data.jobDays?`<p class="notice opd-notice">Jobs are kept for ${esc(data.jobDays)} days, so running applications are judged by that period.</p>`:'';
  const more=data.total>data.items.length?`<p class="notice opd-notice">Showing the first ${esc(data.items.length)} of ${esc(data.total)}. Download the CSV file for all of them.</p>`:'';
  return panel('Unused applications','Deployments that do not run, or run without work. Ask the owner before you undeploy one.',filter+note+kept+more+relTable(['Application','Environment','Why','Unused','Owner',''],rows,'Nothing was unused for that long.'),opdButton('Download CSV','unused-csv')+opdButton('Refresh','refresh'));
};
Object.assign(OPD_ACTIONS,{
  'activity-page'(step){opa.offset=Math.max(0,opa.offset+Number(step)*opa.limit);return opdLoad()},
  'activity-csv'(){return prodDownload('/api/operations/activity.csv'+prodQuery(opaQuery()),'mina-activity.csv')},
  'unused-csv'(){return prodDownload('/api/operations/unused.csv'+prodQuery({days:opa.days}),'mina-unused-applications.csv')},
  'unused-open'(id){const item=(state.deployments||[]).find(x=>x.id===id);if(!item)return toast('This application is no longer in the list. Refresh the page.',true);if(typeof desk!=='undefined')desk.selected=id;return opdOpen('deployment',id,item.application)},
  async 'labels-edit'(id){
    const item=(state.deployments||[]).find(x=>x.id===id);if(!item)return;
    const known=[...new Set((state.deployments||[]).flatMap(x=>x.labels||[]))].sort((a,b)=>a.localeCompare(b));
    const body=field('Labels',input('labels',(item.labels||[]).join(', '),'text','maxlength="450" autocomplete="off" placeholder="payments, nightly"'),'Separate labels with a comma. At most 10. Filter and select applications by label on the Applications page.')+(known.length?`<p class="rel-muted">In use: ${known.slice(0,40).map(esc).join(', ')}</p>`:'');
    const saved=await prodDialog(`Labels of ${item.application} (${item.environment})`,body,{submit:'Save',onSubmit:form=>prodJson(`/api/operations/labels/${opdPath(id)}`,{labels:formValue(form,'labels').split(',').map(x=>x.trim()).filter(Boolean)},'PUT')});
    if(saved){toast('Labels saved');await load()}
  },
});
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-opa-activity]')){event.preventDefault();for(const name of ['action','actor','target','outcome','teamId','since'])opa[name]=formValue(form,name);opa.offset=0;opdLoad()}
  else if(form?.matches?.('[data-opa-unused]')){event.preventDefault();opa.days=Number(formValue(form,'days'))||30;opdLoad()}
});
