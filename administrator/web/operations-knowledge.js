// Operations desk, second part: known errors, announcements and access reviews.
// Adds tabs to operations-desk.js, so it must load after it. Same rules: every API value goes
// through esc(), actions use data-opd attributes handled by the click listener there.
OPD_TABS.splice(1,0,['errors','Known errors',false]);
OPD_TABS.push(['announcements','Announcements',true],['reviews','Access reviews',true]);
const OPK_REPLAY=[['after-fix','Replay after the fix'],['safe','Safe to replay now'],['never','Do not replay']];
const OPK_KINDS={'team-token':'Team access key','service-account':'Service account','directory-group':'Directory group'};
const opk={query:'',reviewId:'',waitingOnly:false,timer:null};
function opkLabel(options,value){return (options.find(([id])=>id===value)||['',value])[1]}
function opkLink(url){return /^https?:\/\//i.test(String(url||''))?`<p><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">More information</a></p>`:''}

// ------------------------------------------------------------- known errors
function opkKnown(value){
  return `<div class="opk-known"><b>${esc(value.title)}</b> ${opdBadge(opkLabel(OPK_REPLAY,value.replay),value.replay==='never'?'critical':value.replay==='safe'?'info':'warning')}${value.cause?`<p><em>Cause:</em> ${esc(value.cause)}</p>`:''}<p><em>Fix:</em> ${esc(value.fix)}</p>${opkLink(value.link)}</div>`;
}
OPD_RENDER.errors=async()=>{
  const [data,known]=await Promise.all([api('/api/operations/failures'),api('/api/operations/known-errors'+prodQuery({q:opk.query}))]);
  opd.cache.failures=data;opd.cache.known=known;
  opdStats('errors',[metric(data.openJobs,'OPEN FAILED JOBS'),metric(data.kinds,'KINDS OF FAILURE'),metric(data.explained,'WITH A KNOWN FIX'),metric(known.length,'KNOWN ERRORS')]);
  const rows=data.groups.map((x,index)=>`<tr><td><b>${esc(x.count)}</b></td><td class="opk-message">${esc(x.message)}<small>${esc(x.faultType)}</small></td><td>${esc(x.applications.slice(0,4).join(', '))}${x.applications.length>4?` and ${x.applications.length-4} more`:''}</td><td>${esc(fmt(x.lastAt))}<small>first ${esc(fmt(x.firstAt))}</small></td><td>${x.known?opkKnown(x.known):'<span class="rel-muted">No fix recorded</span>'}</td><td class="prod-row-actions">${opdButton('Show jobs','failure-jobs',index)}${relCanManage()?(x.known?.replay==='never'?'':opdButton('Replay all','failure-replay',index))+opdButton('Close all','failure-close',index):''}${relCanManage()&&!x.known?opdButton('Record the fix','known-from',index,'primary'):''}</td></tr>`);
  const filter=`<form class="dlv-filters" data-opk-known aria-label="Search known errors"><label>Search${input('q',opk.query,'search','maxlength="200"')}</label><button type="submit">Search</button></form>`;
  const list=known.map(x=>`<tr><td>${opkKnown(x)}</td><td class="opk-message">“${esc(x.messageContains)}”<small>${esc([x.faultType,x.application].filter(Boolean).join(' · ')||'Any application')}</small></td><td>${x.shared?'All teams':esc(relTeam(x.teamId))}<small>${esc(x.updatedBy||x.createdBy)} · ${esc(fmt(x.updatedAt||x.createdAt))}</small></td><td class="prod-row-actions">${x.canEdit?opdButton('Edit','known-edit',x.id)+opdButton('Delete','known-delete',x.id,'danger'):''}</td></tr>`);
  return panel('What is failing','Open failed jobs with the same cause are one row. Numbers and ids in the message are ignored.',relTable(['Jobs','Failure','Where','Last seen','What to do','Actions'],rows,'No open failed jobs.'),opdButton('Refresh','refresh'))
    +panel('Known errors','Record a cause and its fix once; it is shown for every later failure that matches.',filter+relTable(['Error and fix','Matches when the message contains','Shared with','Actions'],list,opk.query?'Nothing found.':'No known errors yet.'),relCanManage()?opdButton('Add known error','known-new','','primary'):'');
};
function opkKnownForm(x={}){
  return field('Title',input('title',x.title||'','text','required minlength="3" maxlength="200" placeholder="Orders database is out of connections"'))
    +field('The message contains',input('messageContains',x.messageContains||'','text','required minlength="4" maxlength="500"'),'Leave out ids, dates and other parts that change')
    +`<div class="form-grid">${field('Fault type',input('faultType',x.faultType||'','text','maxlength="120"'),'Optional. Must be equal')}${field('Application',input('application',x.application||'','text','maxlength="200"'),'Optional. Empty means any application')}</div>`
    +field('Cause',`<textarea name="cause" rows="2" maxlength="4000">${esc(x.cause||'')}</textarea>`)+field('Fix',`<textarea name="fix" rows="4" required minlength="3" maxlength="8000">${esc(x.fix||'')}</textarea>`)
    +`<div class="form-grid">${field('Replay',select('replay',OPK_REPLAY,x.replay||'after-fix'))}${field('Link',input('link',x.link||'','url','maxlength="1000" placeholder="https://"'))}</div>`;
}
function opkKnownPayload(form){return Object.fromEntries(['title','messageContains','faultType','application','cause','fix','replay','link'].map(name=>[name,formValue(form,name)]))}
// The longest part of the message without a changing value is the best text to match on.
function opkStablePart(message){return String(message||'').split('…').map(x=>x.trim()).sort((a,b)=>b.length-a.length)[0]||''}
async function opkGroup(index,title,body,submit,action){
  const x=opd.cache.failures.groups[Number(index)];if(!x)return;
  const result=await prodDialog(title,`<p><b>${esc(x.count)}</b> open job(s): ${esc(x.message)}<br><small>${esc(x.applications.join(', '))}</small></p>${body}`+field('Reason','<input name="reason" required minlength="3" maxlength="500">','Written to the audit trail'),
    {submit,onSubmit:form=>prodJson(`/api/operations/failures/${opdPath(x.id)}/${action(form)}`,{reason:formValue(form,'reason'),seenUntil:x.lastAt})});
  if(!result)return;
  const reasons=[...new Set(result.skipped.map(s=>`${s.application}: ${s.reason}`))].slice(0,3);
  await opdAfter(`${result.done} of ${result.jobs} job(s) done${result.remaining?`, ${result.remaining} still open`:''}${reasons.length?`. ${reasons.join('; ')}`:''}`);
}
async function opkSaveKnown(title,value,id){
  const saved=await prodDialog(title,opkKnownForm(value),{submit:'Save',wide:true,onSubmit:form=>prodJson('/api/operations/known-errors'+(id?`/${opdPath(id)}`:''),opkKnownPayload(form),id?'PUT':'POST')});
  if(saved)await opdAfter('Known error saved');
}

// ------------------------------------------------------------ announcements
OPD_RENDER.announcements=async()=>{
  const values=await api('/api/operations/announcements');const count=name=>values.filter(x=>x.state===name).length;
  opdStats('announcements',[metric(count('SHOWING'),'SHOWING NOW'),metric(count('PLANNED'),'PLANNED'),metric(count('ENDED'),'ENDED')]);
  const rows=values.map(x=>`<tr><td>${opdBadge(x.state.toLowerCase(),x.state==='SHOWING'?'info':x.state==='PLANNED'?'warning':'')}</td><td class="opk-message">${opdBadge(x.severity,x.severity)} ${esc(x.text)}</td><td>${x.teamIds.length?esc(x.teamIds.map(relTeam).join(', ')):'Everyone'}</td><td>${esc(fmt(x.startsAt))}<small>until ${esc(fmt(x.endsAt))}</small></td><td>${esc(x.createdBy)}</td><td class="prod-row-actions">${x.state==='ENDED'?'':opdButton(x.state==='PLANNED'?'Cancel':'End now','announce-end',x.id,'danger')}</td></tr>`);
  return panel('Announcements','A message at the top of every Control Plane page, for example about planned work. It disappears by itself.',relTable(['State','Message','For','Shown','By','Actions'],rows,'No announcements yet.'),opdButton('New announcement','announce-new','','primary'));
};
function opkHidden(){try{return JSON.parse(localStorage.getItem('mina-hidden-announcements')||'[]')}catch{return []}}
function opkBanner(values,hidden=opkHidden()){
  return values.filter(x=>x.severity==='critical'||!hidden.includes(x.id)).map(x=>`<div class="opk-banner ${['info','warning','critical'].includes(x.severity)?x.severity:'info'}" role="${x.severity==='critical'?'alert':'status'}"><b>${x.severity==='critical'?'Important':x.severity==='warning'?'Attention':'Notice'}</b><span>${esc(x.text)}</span>${x.severity==='critical'?'':opdButton('Hide','announce-hide',x.id,'','aria-label="Hide this announcement"')}</div>`).join('');
}
async function opkShowBanner(){
  if(!state.session)return;
  let values;try{values=await api('/api/operations/announcements/active')}catch{return}  // never disturb a page because of the banner
  let box=document.querySelector('#announcements');
  if(!box){const main=document.querySelector('main');if(!main)return;box=document.createElement('div');box.id='announcements';main.prepend(box)}
  const html=opkBanner(values);if(box.dataset.html!==html){box.dataset.html=html;box.innerHTML=html}
}

// ----------------------------------------------------------- access reviews
OPD_RENDER.reviews=async()=>{
  const data=await api('/api/operations/access-reviews');const open=data.reviews.find(x=>!x.completedAt);
  const id=data.reviews.some(x=>x.id===opk.reviewId)?opk.reviewId:open?.id||'';
  const review=id?await api(`/api/operations/access-reviews/${opdPath(id)}`):null;opd.cache.review=review;
  opdStats('reviews',[metric(open?open.waiting:'—','WAITING FOR A DECISION'),metric(open?.overdue?'Overdue':open?new Date(open.dueAt).toLocaleDateString():'—','DUE'),metric(data.accessCount,'WAYS IN NOW'),metric(data.lastCompletedAt?new Date(data.lastCompletedAt).toLocaleDateString():'Never','LAST FINISHED')]);
  let detail='';
  if(review){
    const shown=review.items.map((x,index)=>[x,index]).filter(([x])=>!opk.waitingOnly||!x.decision);
    const rows=shown.map(([x,index])=>`<tr><td><b>${esc(x.name)}</b><small>${esc(OPK_KINDS[x.kind]||x.kind)}</small></td><td>${esc(relTeam(x.teamId))}<small>${esc(x.access.join(', '))}</small></td><td>${x.kind==='directory-group'?'<span class="rel-muted">Not recorded</span>':x.lastUsedAt?esc(fmt(x.lastUsedAt)):'Never seen'}${x.unused?` ${opdBadge(`unused ${Math.floor(x.idleDays)} days`,'warning')}`:''}</td><td>${x.decision?`${opdBadge(x.result,x.decision==='remove'?'critical':'info')}<small>${esc(x.decidedBy)} · ${esc(fmt(x.decidedAt))}</small>${x.note?`<small>${esc(x.note)}</small>`:''}`:opdBadge('waiting','warning')}</td><td class="prod-row-actions">${review.completedAt||x.decision==='remove'?'':(x.decision?'':opdButton('Keep','review-keep',index))+opdButton('Remove','review-remove',index,'danger')}</td></tr>`);
    const filter=`<form class="dlv-filters" data-opk-review aria-label="Filter the review">${checkbox('waiting','Only items waiting for a decision',opk.waitingOnly)}<button type="submit">Filter</button></form>`;
    detail=panel(review.name,review.completedAt?`Finished ${fmt(review.completedAt)} by ${review.completedBy}. It can no longer be changed.`:`Started ${fmt(review.startedAt)} by ${review.startedBy}. Remove takes the access away at once.`,filter+relTable(['Access','Team and rights','Last used','Decision','Actions'],rows,'Nothing is waiting.'),opdButton('Export CSV','review-export',review.id)+(review.completedAt?'':opdButton('Finish review','review-complete',review.id,'primary',review.waiting?`disabled title="${esc(review.waiting)} item(s) still need a decision"`:'')));
  }
  const history=data.reviews.map(x=>`<tr><td><b>${esc(x.name)}</b></td><td>${x.completedAt?opdBadge('finished','info'):x.overdue?opdBadge('overdue','critical'):opdBadge('open','warning')}</td><td>${esc(x.kept)} kept, ${esc(x.removed)} removed${x.waiting?`, ${esc(x.waiting)} waiting`:''}</td><td>${esc(fmt(x.startedAt))}</td><td>${x.completedAt?`${esc(fmt(x.completedAt))}<small>${esc(x.completedBy)}</small>`:`due ${esc(fmt(x.dueAt))}`}</td><td class="prod-row-actions">${x.id===id?'':opdButton('Open','review-open',x.id)}</td></tr>`);
  return detail+panel('Access reviews','Check regularly who can still sign in: team keys, service accounts and directory groups. Finished reviews are kept as evidence for auditors.',relTable(['Review','State','Decisions','Started','Finished','Actions'],history,'No review yet.'),open?'':opdButton('Start a review','review-new','','primary'));
};
function opkDecide(index,body){const review=opd.cache.review,item=review.items[Number(index)];return prodJson(`/api/operations/access-reviews/${opdPath(review.id)}/items/${opdPath(item.id)}`,body)}

Object.assign(OPD_ACTIONS,{
  'known-new'(){return opkSaveKnown('Add a known error',{})},
  'known-from'(index){const x=opd.cache.failures.groups[Number(index)];return opkSaveKnown('Record the fix',{messageContains:opkStablePart(x.message),faultType:x.faultType})},
  'known-edit'(id){const x=opd.cache.known.find(value=>value.id===id);return x&&opkSaveKnown('Edit known error',x,id)},
  async 'known-delete'(id){if(!confirm('Delete this known error? Later failures will no longer show its fix.'))return;await api(`/api/operations/known-errors/${opdPath(id)}`,{method:'DELETE'});await opdAfter('Known error deleted')},
  'failure-replay'(index){return opkGroup(index,'Replay all jobs with this failure','<p class="notice">Fix the cause first: the jobs run again with their original input. At most 100 per application are queued at once; repeat this for the rest.</p>','Queue replays',()=>'replay')},
  'failure-close'(index){return opkGroup(index,'Close all jobs with this failure',field('What happened to them',select('outcome',[['resolve','Handled outside MINA'],['discard','No longer needed: delete the stored input']],'resolve')),'Close jobs',form=>formValue(form,'outcome'))},
  'failure-jobs'(index){
    rops.tab='failed';Object.assign(rops.jobs,{deploymentId:'',status:'OPEN',kind:'',deadLetter:false,q:opkStablePart(opd.cache.failures.groups[Number(index)].message).slice(0,200),offset:0});
    return deskNavigate('runtimeOps');
  },
  async 'announce-new'(){
    const teams=(state.teams||[]).filter(x=>x.id!=='technology-team').map(x=>[x.id,x.name||x.id]);
    const body=field('Message','<textarea name="text" rows="3" required minlength="3" maxlength="600" placeholder="Production deployments are paused on Saturday from 20:00 to 23:00."></textarea>')
      +`<div class="form-grid">${field('Importance',select('severity',[['info','Notice'],['warning','Attention'],['critical','Important: cannot be hidden']],'info'))}${field('Start',input('startsAt','','datetime-local'),'Empty means now')}${field('Show for',select('hours',[[1,'1 hour'],[4,'4 hours'],[12,'12 hours'],[24,'1 day'],[72,'3 days'],[168,'1 week'],[720,'30 days']],24))}</div>`
      +(teams.length?`<fieldset class="prod-fieldset"><legend>Only for these teams (none ticked: everyone)</legend>${checklist('teamIds',teams)}</fieldset>`:'');
    const saved=await prodDialog('New announcement',body,{submit:'Publish',onSubmit:form=>{const start=formValue(form,'startsAt');return prodJson('/api/operations/announcements',{text:formValue(form,'text'),severity:formValue(form,'severity'),hours:formNumber(form,'hours'),startsAt:start?new Date(start).toISOString():null,teamIds:formList(form,'teamIds')})}});
    if(saved){await opkShowBanner();await opdAfter('Announcement saved')}
  },
  async 'announce-end'(id){await prodJson(`/api/operations/announcements/${opdPath(id)}/end`,{});await opkShowBanner();await opdAfter('Announcement ended')},
  async 'announce-hide'(id){try{localStorage.setItem('mina-hidden-announcements',JSON.stringify([...opkHidden(),id].slice(-200)))}catch{}await opkShowBanner()},
  async 'review-new'(){
    const saved=await prodDialog('Start an access review',field('Name',input('name',`Access review ${new Date().toISOString().slice(0,7)}`,'text','required minlength="3" maxlength="160"'))+field('Finish within',select('dueDays',[[7,'1 week'],[14,'2 weeks'],[30,'30 days'],[90,'90 days']],14))+'<p class="notice">Nothing changes until you decide about an item.</p>',{submit:'Start',onSubmit:form=>prodJson('/api/operations/access-reviews',{name:formValue(form,'name'),dueDays:formNumber(form,'dueDays')})});
    if(saved){opk.reviewId=saved.id;await opdAfter('Access review started')}
  },
  'review-open'(id){opk.reviewId=id;return opdLoad()},
  async 'review-keep'(index){await opkDecide(index,{decision:'keep'});await opdAfter('Access kept')},
  async 'review-remove'(index){
    const x=opd.cache.review.items[Number(index)];
    const saved=await prodDialog('Remove access',`<p><b>${esc(x.name)}</b> (${esc(OPK_KINDS[x.kind]||x.kind)}) of ${esc(relTeam(x.teamId))} stops working now. This cannot be undone: new access has to be created if it is needed after all.</p>`+field('Reason','<input name="note" maxlength="500">','Optional. Kept with the review'),{submit:'Remove access',onSubmit:form=>opkDecide(index,{decision:'remove',note:formValue(form,'note')})});
    if(saved)await opdAfter('Access removed');
  },
  async 'review-complete'(id){if(!confirm('Finish this review? It can no longer be changed afterwards.'))return;await prodJson(`/api/operations/access-reviews/${opdPath(id)}/complete`,{});await opdAfter('Access review finished')},
  'review-export'(id){return prodDownload(`/api/operations/access-reviews/${opdPath(id)}/export`,'access-review.csv')},
});
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-opk-known]')){event.preventDefault();opk.query=formValue(form,'q');opdLoad()}
  else if(form?.matches?.('[data-opk-review]')){event.preventDefault();opk.waitingOnly=formChecked(form,'waiting');opdLoad()}
});
pageMeta.operationsDesk[2]='Shift handover, known errors, unusual behaviour, automatic recovery and application owners.';
// load() runs after sign-in and on every refresh; the timer covers a page that stays open.
const previousAnnouncementLoad=load;
load=async function(...values){const result=await previousAnnouncementLoad(...values);opkShowBanner();return result};
opk.timer=setInterval(()=>{if(document.visibilityState==='visible')opkShowBanner()},60000);
// The first load() starts before this file runs, so wait here for its session.
function opkFirstBanner(){if(state.session)opkShowBanner();else setTimeout(opkFirstBanner,500)}
opkFirstBanner();
