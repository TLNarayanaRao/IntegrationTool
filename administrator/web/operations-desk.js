// Operations desk console: shift handover and logbook, unusual behaviour, automatic recovery,
// application ownership and audit forwarding, plus the search dialog (header button, Ctrl+K).
// API: /api/operations/*. Every value from the API is rendered through esc(); actions use
// data-opd attributes and one delegated click handler (no inline script). Dialogs reuse
// prodDialog() and the form helpers from production.js, tables and badges reuse reliability.js,
// so this file must load after both.
const opd={tab:'handover',serial:0,cache:{},stats:{},hours:12,logQuery:'',logOpen:false,ownerQuery:''};
const OPD_TABS=[['handover','Shift handover',false],['unusual','Unusual behaviour',false],['recovery','Automatic recovery',false],['owners','Application owners',false],['forwarding','Audit forwarding',true]];
const OPD_TIERS=[['','Not set'],['1','1 - Business critical'],['2','2 - Important'],['3','3 - Standard'],['4','4 - Low impact']];
const OPD_CATEGORIES=[['note','Note'],['handover','Handover'],['incident','Incident'],['change','Change']];
const OPD_RESULTS={RESTARTED:['Restarted','warning'],RECOVERED:['Recovered','info'],FAILED:['Restart failed','critical'],GAVE_UP:['Gave up','critical']};
function opdTabs(){return OPD_TABS.filter(([, ,tech])=>!tech||relTech())}
function opdButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-opd="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function opdBadge(label,severity){return `<span class="rel-risk ${severity==='critical'?'high':severity==='warning'?'medium':severity==='info'?'low':''}">${esc(label)}</span>`}
function opdPath(id){return encodeURIComponent(id)}
function opdLink(url){return /^https?:\/\//i.test(String(url||''))?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Documentation</a>`:''}
function opdMore(text){return `<small>${esc(text)}</small>`}

// ------------------------------------------------------------------- render
function renderOperationsDesk(){
  if(!opdTabs().some(([id])=>id===opd.tab))opd.tab='handover';
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs" role="tablist" aria-label="Operations desk">${opdTabs().map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===opd.tab}" class="${id===opd.tab?'active':''}" data-opd="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="opdPanel"><div class="empty">Loading…</div></div>`;
  opdLoad();
}
// Counters are shown together with their tab: a slower answer of the tab before must not replace them.
function opdStats(tab,values){opd.stats[tab]=values}
async function opdLoad(){
  const serial=++opd.serial,tab=opd.tab;
  try{const html=await OPD_RENDER[tab]();if(serial===opd.serial&&state.view==='operationsDesk'&&q('#opdPanel')){setStats(opd.stats[tab]||[]);q('#opdPanel').innerHTML=html}}
  catch(error){if(serial===opd.serial&&q('#opdPanel'))q('#opdPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function opdAfter(message){toast(message);await opdLoad()}

function opdEntry(value){
  const open=value.followUp&&!value.doneAt;
  return `<li class="opd-entry ${open?'open':''}"><div class="rel-row"><span>${opdBadge(value.category,'')} ${value.followUp?opdBadge(open?'Follow-up':'Done',open?'warning':'info'):''} ${value.target?`<b>${esc(value.target)}</b>`:''}</span>${open&&relCanManage()?opdButton('Mark done','log-done',value.id):''}</div><p>${esc(value.text)}</p><small>${esc(value.by)} · ${esc(fmt(value.at))}${value.doneAt?` · done by ${esc(value.doneBy)} ${esc(fmt(value.doneAt))}`:''}</small></li>`;
}
function opdEntries(values,empty){return values.length?`<ul class="opd-log">${values.map(opdEntry).join('')}</ul>`:`<div class="empty">${esc(empty)}</div>`}
function opdSection(title,values,empty){return `<section class="opd-block"><h3>${esc(title)} <span>${values.length}</span></h3>${values.length?`<ul class="rel-plain">${values.join('')}</ul>`:`<p class="rel-muted">${esc(empty)}</p>`}</section>`}
function opdHandoverText(h){
  const line=(title,rows)=>[`${title}: ${rows.length||'none'}`,...rows.map(x=>`  - ${x}`)];
  return [`MINA shift handover, last ${h.hours} hours (${fmt(h.generatedAt)})`,
    ...line('Applications needing attention',h.attention.map(x=>`${x.name}: ${x.status}, ${x.message||''}${x.owner?` (owner ${x.owner}${x.contact?`, ${x.contact}`:''})`:''}`)),
    ...line('Firing incidents',h.firing.map(x=>`${x.severity} ${x.ruleName}: ${x.targetName||''}${x.assignee?`, assigned to ${x.assignee}`:', unassigned'}`)),
    ...line('Open follow-ups',h.followUps.map(x=>`${x.target?`${x.target}: `:''}${x.text} (${x.by})`)),
    ...line('Automatic recoveries',h.recoveries.map(x=>`${x.application||x.deploymentId}: ${(OPD_RESULTS[x.result]||[x.result])[0]}, ${x.detail}`)),
    `Incidents resolved: ${h.resolved}`,`Changes made: ${h.changeCount}`,
    ...line('On call',h.onCall.map(x=>`${x.schedule}: ${x.name||'nobody'}`))].join('\n');
}
function opdRecoveryScope(p){return p.deploymentId?prodDeploymentName(p.deploymentId):`Every application in ${p.environment}`}

const OPD_RENDER={
  async handover(){
    const [h,log]=await Promise.all([api(`/api/operations/handover?hours=${encodeURIComponent(opd.hours)}`),api('/api/operations/logbook'+prodQuery({q:opd.logQuery,open:opd.logOpen?'true':''}))]);
    opd.cache.handover=h;
    opdStats('handover',[metric(h.attention.length,'NEED ATTENTION'),metric(h.firing.length,'FIRING INCIDENTS'),metric(h.followUps.length,'OPEN FOLLOW-UPS'),metric(h.changeCount,'CHANGES',`Last ${h.hours} hours`)]);
    const period=`<form class="dlv-filters" data-opd-hours aria-label="Handover period"><label>Period${select('hours',[[8,'Last 8 hours'],[12,'Last 12 hours'],[24,'Last 24 hours'],[72,'Last 3 days'],[168,'Last 7 days']],opd.hours)}</label><button type="submit">Show</button></form>`;
    const summary=`<div class="opd-grid">${opdSection('Need attention',h.attention.map(x=>`<li>${opdBadge(x.status,x.status==='DEGRADED'?'warning':'critical')} <b>${esc(x.name)}</b> ${esc(x.message||'')}${x.owner?opdMore(`Owner ${x.owner}${x.contact?` · ${x.contact}`:''}`):opdMore('No owner recorded')}</li>`),'Every application is healthy.')}`
      +opdSection('Firing incidents',h.firing.map(x=>`<li>${relSeverity(x.severity)} <b>${esc(x.ruleName)}</b> ${esc(x.targetName||'')}${opdMore(x.assignee?`Assigned to ${x.assignee}`:'Unassigned')}</li>`),'Nothing is firing.')
      +opdSection('Automatic recovery',h.recoveries.map(x=>`<li>${opdBadge(...(OPD_RESULTS[x.result]||[x.result,'']))} <b>${esc(x.application||x.deploymentId)}</b> ${esc(x.detail)}${opdMore(fmt(x.at))}</li>`),'No automatic restarts.')
      +opdSection('On call now',h.onCall.map(x=>`<li><b>${esc(x.schedule)}</b> ${esc(x.name||'nobody')}</li>`),'No on-call schedule.')
      +opdSection('Changes',h.changes.slice(0,12).map(x=>`<li><b>${esc(x.action)}</b> ${esc(x.targetName||'')}${opdMore(`${x.actor} · ${fmt(x.time)}${x.outcome==='success'?'':` · ${x.outcome}`}`)}</li>`),'No changes.')+'</div>';
    const filter=`<form class="dlv-filters" data-opd-log aria-label="Filter logbook"><label>Search notes${input('q',opd.logQuery,'search','maxlength="200"')}</label>${checkbox('open','Open follow-ups only',opd.logOpen)}<button type="submit">Filter</button></form>`;
    return panel('Shift handover','What the next shift needs to know, collected from the Control Plane.',period+summary,opdButton('Copy as text','handover-copy'))
      +panel('Logbook','Notes stay as written: they cannot be edited or deleted.',filter+opdEntries(log,'No notes yet.'),relCanManage()?opdButton('Add note','log-new','','primary'):'');
  },

  async unusual(){
    const data=await api('/api/operations/unusual');opd.cache.unusual=data;const rows=data.applications,count=name=>rows.filter(x=>x.status===name).length;
    opdStats('unusual',[metric(count('UNUSUAL'),'UNUSUAL'),metric(count('NORMAL'),'NORMAL'),metric(count('LEARNING'),'LEARNING',`Needs ${data.minimumDays} days`),metric(data.notCollecting.length,'NOT WATCHED','Activity metrics are off')]);
    const show=(value,unit='')=>value==null?'—':`${prodNumber(value)}${unit}`;
    const body=rows.map(x=>`<tr><td><b>${esc(x.application||x.deploymentId)}</b><small>${esc(x.environment||'')}</small></td><td>${opdBadge(x.status.toLowerCase(),x.status==='UNUSUAL'?'critical':x.status==='NORMAL'?'info':'')}${x.muted?opdMore(`Expected until ${fmt(x.muted.until)}: ${x.muted.reason}`):''}</td><td>${x.findings.length?`<ul class="rel-factors">${x.findings.map(f=>`<li>${opdBadge(f.label,f.severity)} ${esc(f.detail)}<small>Since ${esc(fmt(f.since))}</small></li>`).join('')}</ul>`:`<span class="rel-muted">${x.status==='LEARNING'?`${esc(x.historyDays)} of ${esc(data.minimumDays)} days of history`:'As usual'}</span>`}</td><td>${show(x.current.runs)} runs<small>${x.normal?`usually ${show(x.normal.runs)}`:''}</small></td><td>${show(x.current.averageMs,' ms')}<small>${x.normal?`usually ${show(x.normal.averageMs,' ms')}`:''}</small></td><td class="prod-row-actions">${!relCanManage()?'':x.muted?opdButton('Watch again','unusual-watch',x.deploymentId):x.findings.length?opdButton('This is expected','unusual-expected',x.deploymentId):''}</td></tr>`);
    const off=data.notCollecting.length?`<p class="notice opd-notice">Not watched because activity metrics are off: ${data.notCollecting.map(x=>`${esc(x.application||x.deploymentId)} (${esc(x.environment||'')})`).join(', ')}. Turn them on in the application's Metrics tab.</p>`:'';
    return panel('Unusual behaviour',`The last ${data.windowMinutes} minutes compared with the same time on earlier days. There are no thresholds to set. ${data.checkedAt?`Last checked ${fmt(data.checkedAt)}.`:'Not checked yet.'}`,off+relTable(['Application','Status','What is different','Runs','Average time','Actions'],body,'No running application collects activity metrics yet.'),opdButton('Refresh','refresh'));
  },

  async recovery(){
    const data=await api('/api/operations/recovery');opd.cache.recovery=data;
    opdStats('recovery',[metric(data.policies.filter(x=>x.enabled).length,'ACTIVE POLICIES'),metric(data.recovering.filter(x=>!x.gaveUp).length,'RECOVERING NOW'),metric(data.recovering.filter(x=>x.gaveUp).length,'NEED A PERSON'),metric(data.events.filter(x=>x.result==='RESTARTED').length,'RESTARTS','Recent history')]);
    const now=data.recovering.map(x=>`<tr><td><b>${esc(x.application||x.deploymentId)}</b><small>${esc(x.environment||'')}</small></td><td>${opdBadge(x.status,'critical')}<small>since ${esc(fmt(x.since))}</small></td><td>${esc(x.attempts)} of ${esc(x.maxAttempts)}</td><td>${x.gaveUp?opdBadge('Someone must look at it','critical'):x.waiting?`Waiting: ${esc(x.waiting)}`:'Will restart when due'}</td></tr>`);
    const policies=data.policies.map(p=>`<tr><td><b>${esc(p.name)}</b><small>${esc(opdRecoveryScope(p))}</small></td><td>${p.enabled?opdBadge('on','info'):opdBadge('off','')}</td><td>${esc(p.statuses.join(', '))} for ${esc(p.unhealthySeconds)} s</td><td>${esc(p.maxAttempts)} in ${esc(p.windowMinutes)} min<small>first wait ${esc(p.backoffSeconds)} s, then doubling<br>${opdGivesUp(p)}</small></td><td class="prod-row-actions">${relCanManage()&&(relTech()||p.deploymentId)?opdButton('Edit','recovery-edit',p.id)+opdButton('Delete','recovery-delete',p.id,'danger'):''}</td></tr>`);
    const history=data.events.slice(0,50).map(x=>`<tr><td>${esc(fmt(x.at))}</td><td><b>${esc(x.application||x.deploymentId)}</b><small>${esc(x.environment||'')}</small></td><td>${opdBadge(...(OPD_RESULTS[x.result]||[x.result,'']))}</td><td>${esc(x.detail)}<small>${esc(x.policyName)}</small></td></tr>`);
    return (now.length?panel('Failing now','Applications covered by a policy that are not healthy.',relTable(['Application','Health','Restarts','Next'],now,'')):'')
      +panel('Recovery policies','Restart an application that stays unhealthy, a limited number of times. Applications you stopped, and those in a maintenance window, are left alone.',relTable(['Policy','State','Restart when','Limit','Actions'],policies,'No recovery policy yet: failed applications wait for an operator.'),relCanManage()?opdButton('New policy','recovery-new','','primary'):'')
      +panel('Recovery history','Every automatic restart and its result.',relTable(['Time','Application','Result','Detail'],history,'No automatic restarts yet.'),opdButton('Refresh','refresh'));
  },

  async owners(){
    const values=await api('/api/operations/owners');opd.cache.owners=values;const words=opd.ownerQuery.toLowerCase();
    opdStats('owners',[metric(values.length,'APPLICATIONS'),metric(values.filter(x=>!x.owner).length,'WITHOUT OWNER'),metric(values.filter(x=>x.tier==='1').length,'BUSINESS CRITICAL'),metric(values.filter(x=>!x.contact).length,'WITHOUT CONTACT')]);
    const filter=`<form class="dlv-filters" data-opd-owners aria-label="Filter applications"><label>Search${input('q',opd.ownerQuery,'search','maxlength="200"')}</label><button type="submit">Filter</button></form>`;
    const rows=values.map((x,index)=>[x,index]).filter(([x])=>!words||`${x.application} ${x.owner} ${x.contact} ${relTeam(x.teamId)}`.toLowerCase().includes(words)).map(([x,index])=>`<tr><td><b>${esc(x.application)}</b><small>${esc(relTeam(x.teamId))} · ${esc(x.environments.join(', '))}</small></td><td>${x.owner?esc(x.owner):opdBadge('missing','warning')}<small>${esc(x.supportHours)}</small></td><td>${x.contact?esc(x.contact):opdBadge('missing','warning')}</td><td>${x.tier?esc((OPD_TIERS.find(([id])=>id===x.tier)||['',x.tier])[1]):opdBadge('missing','warning')}</td><td>${esc(x.description)}${x.documentationUrl?`<small>${opdLink(x.documentationUrl)}</small>`:''}</td><td class="prod-row-actions">${relCanManage()?opdButton('Edit','owner-edit',index):''}</td></tr>`);
    return panel('Application owners','Who to call, and how much it matters. Shown in the handover and found by search.',filter+relTable(['Application','Owner','Contact','Importance','About','Actions'],rows,'No applications.'));
  },

  async forwarding(){
    const data=await api('/api/operations/audit-forwarding');opd.cache.forwarding=data;const c=data.config,s=data.status,configured=Boolean(c.type);
    opdStats('forwarding',[metric(!configured?'Not set up':c.enabled?'On':'Off','FORWARDING'),metric(s.sentTotal||0,'EVENTS SENT'),metric(s.pending||0,'WAITING'),metric(s.failures||0,'FAILURES IN A ROW')]);
    const target=c.type==='syslog'?`Syslog ${c.protocol.toUpperCase()} ${c.host}:${c.port}`:`${c.type==='splunk'?'Splunk HEC':'HTTPS'} ${c.url||''}`;
    const body=configured?`<div class="opd-detail"><p><b>${esc(target)}</b></p><p>${s.lastSentAt?`Last sent ${esc(fmt(s.lastSentAt))}.`:'Nothing sent yet.'}${c.authorizationConfigured?' An Authorization value is stored.':''}</p>${s.error?`<p class="notice failure">${esc(s.error)}. Failed ${esc(fmt(s.failedAt))}; events wait and are sent again.</p>`:''}${s.missedEvents?'<p class="notice failure">Some events were not forwarded because the outage lasted too long. They are still in the audit ledger.</p>':''}${c.protocol==='udp'?'<p class="notice">UDP does not confirm delivery. Use TCP or TLS if every event must arrive.</p>':''}</div>`
      :'<div class="empty">Send every audit event to your SIEM: Splunk, an HTTPS collector, or a syslog server.</div>';
    return panel('Audit forwarding','Sends new audit events to your security team\'s system. After an outage it carries on where it stopped.',body,(configured?opdButton('Send test event','forward-test')+opdButton('Send now','forward-send')+opdButton('Remove','forward-delete','','danger'):'')+opdButton(configured?'Edit':'Set up','forward-edit','','primary'));
  },
};

// ------------------------------------------------------------------- forms
function opdDeployments(value=''){return select('deploymentId',[['','None'],...(state.deployments||[]).filter(x=>x.state!=='UNDEPLOYED').map(x=>[x.id,`${x.application} · ${x.environment}`])],value)}
function opdRecoveryForm(p={}){
  const environments=[...new Set((state.deployments||[]).map(x=>x.environment).filter(Boolean))].sort();
  const statuses=p.statuses||['UNHEALTHY','UNRESPONSIVE'];
  return `<div class="form-grid">${field('Name',input('name',p.name||'','text','required maxlength="120"'))}${field('Application',opdDeployments(p.deploymentId||''))}${relTech()?field('Or a whole environment',select('environment',[['','None'],...environments.map(e=>[e,e])],p.environment||''),'An application with its own policy uses that one'):''}</div>`
    +`<fieldset class="prod-fieldset"><legend>Restart when health is</legend>${checklist('statuses',[['UNHEALTHY','Unhealthy: workers exited or start failed'],['UNRESPONSIVE','Unresponsive: heartbeat stopped'],['DEGRADED','Degraded: fewer workers than configured']],statuses)}</fieldset>`
    +`<div class="form-grid">${field('For at least (seconds)',input('unhealthySeconds',p.unhealthySeconds??120,'number','min="30" max="86400" required'))}${field('Restarts allowed',input('maxAttempts',p.maxAttempts??3,'number','min="1" max="20" required'))}${field('Within (minutes)',input('windowMinutes',p.windowMinutes??60,'number','min="5" max="1440" required'))}${field('Wait before the second restart (seconds)',input('backoffSeconds',p.backoffSeconds??60,'number','min="15" max="3600" required'),'Doubles after every restart')}</div>${checkbox('enabled','Policy is on',p.enabled!==false)}`;
}
/* The restarts and the doubling waits between them; the time that a restart itself takes comes on top. */
function opdGivesUp(p){const seconds=(p.maxAttempts-1)*p.unhealthySeconds>(2**(p.maxAttempts-1)-1)*p.backoffSeconds?p.maxAttempts*p.unhealthySeconds:p.unhealthySeconds+(2**(p.maxAttempts-1)-1)*p.backoffSeconds+p.unhealthySeconds;return seconds>172800?`gives up after about ${Math.round(seconds/86400)} days`:seconds>7200?`gives up after about ${Math.round(seconds/3600)} hours`:`gives up after about ${Math.max(1,Math.round(seconds/60))} minutes`}
function opdRecoveryPayload(form){return {name:formValue(form,'name'),deploymentId:formValue(form,'deploymentId')||null,environment:formValue(form,'environment')||null,statuses:formList(form,'statuses'),unhealthySeconds:formNumber(form,'unhealthySeconds'),maxAttempts:formNumber(form,'maxAttempts'),windowMinutes:formNumber(form,'windowMinutes'),backoffSeconds:formNumber(form,'backoffSeconds'),enabled:formChecked(form,'enabled')}}
function opdForwardForm(c={}){
  return `${field('Send to',select('type',[['https','HTTPS collector (JSON)'],['splunk','Splunk HTTP Event Collector'],['syslog','Syslog server (RFC 5424)']],c.type||'https'))}`
    +`<fieldset class="prod-fieldset" data-opd-for="https splunk"><legend>HTTPS and Splunk</legend>${field('Address',input('url',c.url||'','url','maxlength="2048" placeholder="https://siem.example.com/audit"'))}${field('Authorization value',input('authorization','','password','autocomplete="new-password" maxlength="4000"'),c.authorizationConfigured?'Leave empty to keep the stored value':'For example "Splunk <token>" or "Bearer <token>"')}</fieldset>`
    +`<fieldset class="prod-fieldset" data-opd-for="syslog"><legend>Syslog</legend><div class="form-grid">${field('Server',input('host',c.host||'','text','maxlength="253"'))}${field('Port',input('port',c.port||6514,'number','min="1" max="65535"'))}${field('Protocol',select('protocol',[['tls','TLS (encrypted)'],['tcp','TCP'],['udp','UDP (no confirmation)']],c.protocol||'tls'))}</div></fieldset>`
    +checkbox('enabled','Forwarding is on',c.enabled!==false);
}
function opdForwardPayload(form){const type=formValue(form,'type');return {type,enabled:formChecked(form,'enabled'),...(type==='syslog'?{host:formValue(form,'host'),port:formNumber(form,'port')||6514,protocol:formValue(form,'protocol')}:{url:formValue(form,'url'),authorization:formValue(form,'authorization')||null})}}
function opdForwardFields(form){for(const set of form.querySelectorAll('[data-opd-for]')){const on=set.dataset.opdFor.split(' ').includes(formValue(form,'type'));set.hidden=!on;set.disabled=!on}}

// ------------------------------------------------------------------- actions
const OPD_ACTIONS={
  tab(id){opd.tab=id;renderOperationsDesk()},
  refresh(){return opdLoad()},
  async 'handover-copy'(){
    const text=opdHandoverText(opd.cache.handover);
    try{await navigator.clipboard.writeText(text);toast('Handover copied')}
    catch{await prodDialog('Shift handover',`<textarea class="prod-code" rows="16" readonly aria-label="Shift handover as text">${esc(text)}</textarea>`,{wide:true})}
  },
  async 'log-new'(){
    const body=field('Note','<textarea name="text" rows="5" required maxlength="4000"></textarea>')+`<div class="form-grid">${field('Kind',select('category',OPD_CATEGORIES,'note'))}${field('Application',opdDeployments())}</div>${checkbox('followUp','The next shift must follow this up')}`;
    const r=await prodDialog('Add a logbook note',body,{submit:'Add note',onSubmit:form=>prodJson('/api/operations/logbook',{text:formValue(form,'text'),category:formValue(form,'category'),deploymentId:formValue(form,'deploymentId')||null,followUp:formChecked(form,'followUp')})});
    if(r)await opdAfter('Note added');
  },
  async 'log-done'(id){await prodJson(`/api/operations/logbook/${opdPath(id)}/done`,{});await opdAfter('Follow-up done')},
  async 'unusual-expected'(id){
    const r=await prodDialog(`Expected: ${prodDeploymentName(id)}`,field('Reason','<input name="reason" required minlength="3" maxlength="500" placeholder="Month-end load">')+field('For',select('hours',[[4,'4 hours'],[24,'1 day'],[72,'3 days'],[168,'1 week'],[720,'30 days']],24),'No notifications are sent for this application until then'),{submit:'Mark as expected',onSubmit:form=>prodJson(`/api/operations/unusual/${opdPath(id)}/expected`,{reason:formValue(form,'reason'),hours:formNumber(form,'hours')})});
    if(r)await opdAfter('Marked as expected');
  },
  async 'unusual-watch'(id){await api(`/api/operations/unusual/${opdPath(id)}/expected`,{method:'DELETE'});await opdAfter('Watching again')},
  async 'recovery-new'(){const r=await prodDialog('New recovery policy',opdRecoveryForm(),{submit:'Create',wide:true,onSubmit:form=>prodJson('/api/operations/recovery/policies',opdRecoveryPayload(form))});if(r)await opdAfter('Recovery policy created')},
  async 'recovery-edit'(id){const p=opd.cache.recovery?.policies.find(x=>x.id===id);if(!p)return;const r=await prodDialog(`Edit ${p.name}`,opdRecoveryForm(p),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/operations/recovery/policies/${opdPath(id)}`,opdRecoveryPayload(form),'PUT')});if(r)await opdAfter('Recovery policy saved')},
  async 'recovery-delete'(id){if(!confirm('Delete this recovery policy? Failed applications it covers will wait for an operator.'))return;await api(`/api/operations/recovery/policies/${opdPath(id)}`,{method:'DELETE'});await opdAfter('Recovery policy deleted')},
  async 'owner-edit'(index){
    const x=opd.cache.owners?.[Number(index)];if(!x)return;
    const body=`<div class="form-grid">${field('Owner',input('owner',x.owner,'text','maxlength="160"'),'A person or a team')}${field('Contact',input('contact',x.contact,'text','maxlength="300"'),'Email, phone or chat channel')}${field('Importance',select('tier',OPD_TIERS,x.tier))}${field('Support hours',input('supportHours',x.supportHours,'text','maxlength="160" placeholder="24x7 or Mon-Fri 9-18"'))}</div>${field('What it does',`<textarea name="description" rows="3" maxlength="2000">${esc(x.description)}</textarea>`)}${field('Documentation link',input('documentationUrl',x.documentationUrl,'url','maxlength="1000" placeholder="https://"'))}`;
    const names=['owner','contact','tier','supportHours','description','documentationUrl'];
    const r=await prodDialog(`Owner of ${x.application}`,body,{submit:'Save',onSubmit:form=>prodJson('/api/operations/owners',{application:x.application,teamId:x.teamId,...Object.fromEntries(names.map(name=>[name,formValue(form,name)]))},'PUT')});
    if(r)await opdAfter('Owner saved');
  },
  async 'forward-edit'(){
    const done=prodDialog('Audit forwarding',opdForwardForm(opd.cache.forwarding?.config),{submit:'Save',onSubmit:form=>prodJson('/api/operations/audit-forwarding',opdForwardPayload(form),'PUT')});
    const form=[...document.querySelectorAll('dialog.prod-dialog form')].at(-1);
    if(form){opdForwardFields(form);form.elements.type.addEventListener('change',()=>opdForwardFields(form))}
    if(await done)await opdAfter('Audit forwarding saved');
  },
  async 'forward-test'(){const r=await prodJson('/api/operations/audit-forwarding/test',{});toast(r.confirmed?'The test event was accepted':'The test event was sent. UDP does not confirm that it arrived')},
  async 'forward-send'(){const r=await prodJson('/api/operations/audit-forwarding/send',{});await opdAfter(r.error?`Not sent: ${r.error}`:`${r.sent} event(s) sent`)},
  async 'forward-delete'(){if(!confirm('Stop forwarding and remove the target with its stored credential?'))return;await api('/api/operations/audit-forwarding',{method:'DELETE'});await opdAfter('Audit forwarding removed')},
};

// ------------------------------------------------------------------- search
const OPD_KINDS={page:'Page',deployment:'Application',package:'Package',machine:'Machine',team:'Team',incident:'Incident',change:'Change request',runbook:'Runbook','known-error':'Known error',logbook:'Logbook'};
function opdPages(text){
  const words=text.toLowerCase().split(/\s+/).filter(Boolean);
  return [...document.querySelectorAll('#nav [data-view]')].filter(b=>!b.hidden).map(b=>({kind:'page',id:b.dataset.view,title:b.textContent.trim(),detail:pageMeta[b.dataset.view]?.[2]||''})).filter(p=>words.every(w=>`${p.title} ${p.detail}`.toLowerCase().includes(w))).slice(0,6);
}
function opdOpen(kind,id,title){
  if(kind==='page')return deskNavigate(id);
  if(kind==='deployment'||kind==='package'){
    // Clear filters left from earlier, or the application could be hidden by them.
    Object.assign(desk,{query:title,state:'ALL',plane:'ALL',section:kind==='package'?'packages':'deployments'});
    if(typeof ops!=='undefined')Object.assign(ops,{environment:'',team:'',health:'',label:'',attention:false,favorites:false});
    return deskNavigate('applications');
  }
  if(kind==='incident'){rel.tab='incidents';rel.incidentStatus='';return deskNavigate('reliability')}
  if(kind==='change'){chg.tab='changes';return deskNavigate('changeControl')}
  if(kind==='runbook'){rops.tab='runbooks';return deskNavigate('runtimeOps')}
  if(kind==='known-error'){opd.tab='errors';opk.query=title;return deskNavigate('operationsDesk')}
  if(kind==='logbook'){opd.tab='handover';opd.logQuery=title.slice(0,60);opd.logOpen=false;return deskNavigate('operationsDesk')}
  return deskNavigate(kind==='team'?'teams':'dataPlanes');
}
function opdResults(values,text){
  return values.length?values.map((x,index)=>`<button type="button" role="option" id="opdHit${index}" aria-selected="${index===0}" class="opd-hit" data-kind="${esc(x.kind)}" data-id="${esc(x.id)}" data-title="${esc(x.title)}"><span>${esc(OPD_KINDS[x.kind]||x.kind)}</span><b>${esc(x.title)}</b><small>${esc(x.detail)}</small></button>`).join(''):`<div class="empty">${text?'Nothing found.':'Type a name, owner, version, machine, ticket or page.'}</div>`;
}
function opdSearch(){
  if(document.querySelector('dialog[open]'))return;
  const dialog=document.createElement('dialog');dialog.className='prod-dialog opd-search';
  dialog.innerHTML=`<div class="opd-search-box"><input type="search" placeholder="Search applications, machines, incidents, pages…" aria-label="Search the Control Plane" role="combobox" aria-expanded="true" aria-controls="opdHits" maxlength="200" spellcheck="false"><button type="button" class="icon" data-close aria-label="Close">×</button></div><div id="opdHits" class="opd-hits" role="listbox">${opdResults([],'')}</div>`;
  document.body.append(dialog);
  const box=dialog.querySelector('input'),list=dialog.querySelector('#opdHits');let timer,serial=0;
  const hits=()=>[...list.querySelectorAll('.opd-hit')],current=()=>list.querySelector('[aria-selected="true"]');
  const pick=hit=>{for(const other of hits())other.setAttribute('aria-selected',String(other===hit));box.setAttribute('aria-activedescendant',hit?.id||'');hit?.scrollIntoView({block:'nearest'})};
  const open=hit=>{if(!hit)return;dialog.close();opdOpen(hit.dataset.kind,hit.dataset.id,hit.dataset.title)};
  const run=async()=>{
    const text=box.value.trim(),mine=++serial;
    if(!text){list.innerHTML=opdResults([],'');return}
    const pages=opdPages(text);
    try{const found=await api('/api/operations/search'+prodQuery({q:text}));if(mine===serial)list.innerHTML=opdResults([...found.results,...pages],text)}
    catch(error){if(mine===serial)list.innerHTML=`<p class="notice failure">${esc(error.message)}</p>${pages.length?opdResults(pages,text):''}`}
    if(mine===serial)pick(hits()[0]);
  };
  box.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(run,180)});
  box.addEventListener('keydown',event=>{
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();const all=hits();if(all.length)pick(all[(all.indexOf(current())+(event.key==='ArrowDown'?1:-1)+all.length)%all.length])}
    else if(event.key==='Enter'){event.preventDefault();open(current())}
  });
  list.addEventListener('click',event=>open(event.target.closest('.opd-hit')));
  dialog.querySelector('[data-close]').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>{clearTimeout(timer);dialog.remove()},{once:true});
  dialog.showModal();box.focus();
}

document.addEventListener('click',event=>{
  if(event.target.closest?.('#openSearch'))return opdSearch();
  const button=event.target.closest?.('[data-opd]');if(!button||button.disabled)return;
  const handler=OPD_ACTIONS[button.dataset.opd];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-opd-hours]')){event.preventDefault();opd.hours=formNumber(form,'hours')||12;opdLoad()}
  else if(form?.matches?.('[data-opd-log]')){event.preventDefault();opd.logQuery=formValue(form,'q');opd.logOpen=formChecked(form,'open');opdLoad()}
  else if(form?.matches?.('[data-opd-owners]')){event.preventDefault();opd.ownerQuery=formValue(form,'q');opdLoad()}
});

pageMeta.operationsDesk=['RUN & DELIVER','Operations desk','Shift handover, unusual behaviour, automatic recovery and application owners.'];
const previousOperationsDeskRender=render;
render=function(){return state.view==='operationsDesk'?renderOperationsDesk():previousOperationsDeskRender()};
