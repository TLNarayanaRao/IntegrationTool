// Operations desk: operating hours. Stops applications outside working hours and starts them again.
// Adds a tab to operations-desk.js, so it must load after coming-up.js. Every API value goes through esc().
OPD_TABS.splice(OPD_TABS.findIndex(([id])=>id==='recovery')+1,0,['hours','Operating hours',false]);
const OPH_DAYS=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
const OPH_RESULTS={STOPPED:['Stopped',''],STARTED:['Started','info'],STOP_FAILED:['Stop failed','warning'],START_FAILED:['Start failed','critical']};

function ophDays(days){
  const text=[...days].sort().join('');
  if(text==='0123456')return 'Every day';
  if(text==='01234')return 'Monday to Friday';
  return days.map(d=>OPH_DAYS[d]).join(', ');
}
function ophWhen(t){
  const times=t.opens===t.closes?'all day':`${t.opens} to ${t.closes}${t.closes<t.opens?' the next day':''}`;
  return `${ophDays(t.days)}, ${times} (${t.timeZone})`;
}
function ophNext(t){
  if(!t.enabled)return '—';
  if(!t.nextChange)return 'Always open';
  return `${t.openNow?'Closes':'Opens'} ${fmt(t.nextChange)}`;
}
OPD_RENDER.hours=async()=>{
  const data=await api('/api/operations/hours');opd.cache.hours=data;
  const closed=data.applications.filter(x=>!x.openNow);
  opdStats('hours',[metric(data.timetables.filter(x=>x.enabled).length,'ACTIVE TIMETABLES'),metric(data.applications.length,'APPLICATIONS COVERED'),metric(closed.length,'CLOSED NOW'),metric(data.events.filter(x=>x.result.endsWith('FAILED')).length,'FAILURES','Recent history')]);
  const can=t=>relCanManage()&&(relTech()||t.deploymentId);
  const tables=data.timetables.map(t=>`<tr><td><b>${esc(t.name)}</b><small>${esc(opdRecoveryScope(t))}</small></td><td>${!t.enabled?opdBadge('off',''):t.openNow?opdBadge('open','info'):opdBadge('closed','warning')}${t.keepUntil?opdMore(`Kept running until ${fmt(t.keepUntil)}`):''}</td><td>${esc(ophWhen(t))}<small>${esc(t.openHoursPerWeek)} of 168 hours a week</small></td><td>${esc(ophNext(t))}</td><td class="prod-row-actions">${can(t)?(t.enabled?opdButton(t.keepUntil?'Close as planned':'Keep running',t.keepUntil?'hours-close':'hours-keep',t.id):'')+opdButton('Edit','hours-edit',t.id)+opdButton('Delete','hours-delete',t.id,'danger'):''}</td></tr>`);
  const covered=data.applications.map(x=>`<tr><td><b>${esc(x.application||x.deploymentId)}</b><small>${esc(x.environment||'')}</small></td><td>${esc(x.state)}</td><td>${esc(x.timetable)}</td><td>${x.waiting?`Waiting: ${esc(x.waiting)}`:x.startsAgain?'Starts at opening time':!x.openNow&&x.state==='RUNNING'?'Started by someone; runs until the next closing time':'—'}</td></tr>`);
  const history=data.events.slice(0,50).map(x=>`<tr><td>${esc(fmt(x.at))}</td><td><b>${esc(x.application||x.deploymentId)}</b><small>${esc(x.environment||'')}</small></td><td>${opdBadge(...(OPH_RESULTS[x.result]||[x.result,'']))}</td><td>${esc(x.detail)}<small>${esc(x.timetableName)}</small></td></tr>`);
  return panel('Operating hours','Stop applications at closing time and start them again at opening time. What a person stopped stays stopped. Protected environments cannot have operating hours.',relTable(['Timetable','Now','Open','Next','Actions'],tables,'No timetable yet: applications run day and night.'),relCanManage()?opdButton('New timetable','hours-new','','primary'):'')
    +(covered.length?panel('Applications','Every application that a timetable covers.',relTable(['Application','State','Timetable','Next'],covered,'')):'')
    +panel('History','Every automatic stop and start.',relTable(['Time','Application','Result','Detail'],history,'Nothing stopped or started yet.'),opdButton('Refresh','refresh'));
};
function ophZone(){
  const offset=-new Date().getTimezoneOffset(),pad=n=>String(n).padStart(2,'0'),size=Math.abs(offset);
  return offset?`${offset<0?'-':'+'}${pad(Math.floor(size/60))}:${pad(size%60)}`:'UTC';
}
function ophForm(t={}){
  const environments=[...new Set((state.deployments||[]).map(x=>x.environment).filter(Boolean))].sort();
  return `<div class="form-grid">${field('Name',input('name',t.name||'','text','required maxlength="120" placeholder="Office hours"'))}${field('Application',opdDeployments(t.deploymentId||''))}${relTech()?field('Or a whole environment',select('environment',[['','None'],...environments.map(e=>[e,e])],t.environment||''),'An application with its own timetable uses that one'):''}</div>`
    +`<fieldset class="prod-fieldset"><legend>Open on</legend>${checklist('days',OPH_DAYS.map((d,i)=>[String(i),d]),(t.days||[0,1,2,3,4]).map(String))}</fieldset>`
    +`<div class="form-grid">${field('Opens',input('opens',t.opens||'08:00','time','required'))}${field('Closes',input('closes',t.closes||'18:00','time','required'),'Before the opening time means the next day; the same time means all day')}${field('Time zone',input('timeZone',t.timeZone||ophZone(),'text','required maxlength="64" placeholder="+05:30 or Europe/Berlin"'),'An offset such as +05:30 does not follow daylight saving time; a name such as Europe/Berlin does')}</div>${checkbox('enabled','Timetable is on',t.enabled!==false)}<p class="notice opd-notice">It takes effect at the next opening or closing time.</p>`;
}
function ophPayload(form){return {name:formValue(form,'name'),deploymentId:formValue(form,'deploymentId')||null,environment:formValue(form,'environment')||null,days:formList(form,'days').map(Number),opens:formValue(form,'opens').slice(0,5),closes:formValue(form,'closes').slice(0,5),timeZone:formValue(form,'timeZone'),enabled:formChecked(form,'enabled')}}
Object.assign(OPD_ACTIONS,{
  async 'hours-new'(){const r=await prodDialog('New timetable',ophForm(),{submit:'Create',wide:true,onSubmit:form=>prodJson('/api/operations/hours',ophPayload(form))});if(r)await opdAfter('Timetable created')},
  async 'hours-edit'(id){const t=opd.cache.hours?.timetables.find(x=>x.id===id);if(!t)return;const r=await prodDialog(`Edit ${t.name}`,ophForm(t),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/operations/hours/${opdPath(id)}`,ophPayload(form),'PUT')});if(r)await opdAfter('Timetable saved')},
  async 'hours-keep'(id){
    const t=opd.cache.hours?.timetables.find(x=>x.id===id);if(!t)return;
    const r=await prodDialog(`Keep ${t.name} running`,field('For',select('hours',[[1,'1 hour'],[2,'2 hours'],[4,'4 hours'],[8,'8 hours'],[24,'1 day'],[72,'3 days']],2),'Counted from now. Applications that are already stopped start again.'),{submit:'Keep running',onSubmit:form=>prodJson(`/api/operations/hours/${opdPath(id)}/keep`,{hours:formNumber(form,'hours')})});
    if(r)await opdAfter('Closing is postponed');
  },
  async 'hours-close'(id){await prodJson(`/api/operations/hours/${opdPath(id)}/keep`,{hours:0});await opdAfter('Closes as planned')},
  async 'hours-delete'(id){if(!confirm('Delete this timetable? Applications it has stopped stay stopped until someone starts them.'))return;const r=await api(`/api/operations/hours/${opdPath(id)}`,{method:'DELETE'});await opdAfter(r.stillStopped?`Timetable deleted. ${r.stillStopped} application(s) are still stopped`:'Timetable deleted')},
});
