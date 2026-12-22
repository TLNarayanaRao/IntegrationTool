// Console: channel event subscriptions, expiry edit/renew, the Reliability incidents
// tab (assign, notes, resolve, what changed) and the Change control approvals inbox.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'production',session,applications:[],deployments:[],dataPlanes:[],teams:[{id:'technology-team',name:'Technology',status:'ACTIVE'}]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,teamName:x=>String(x||''),location:{origin:'https://cp.test'},
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},confirm:()=>true,
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],getElementById:()=>null,visibilityState:'visible'},
    api:async(url,options)=>{requested.push(options?.method?`${options.method} ${url} ${options.body||''}`:url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  for(const file of ['production.js','reliability.js','change-control.js'])vm.runInContext(fs.readFileSync(`${__dirname}/../web/${file}`,'utf8'),c);
  return c;
}
// A form stand-in for prodDialog's onSubmit: values by name, checked lists by name.
function fakeForm(values={},lists={}){
  return {elements:Object.fromEntries(Object.entries(values).map(([k,v])=>[k,{value:v,checked:v===true}])),
    querySelectorAll:selector=>{const name=/name="([^"]+)"/.exec(selector)?.[1];return (lists[name]||[]).map(value=>({value}))},querySelector:()=>null};
}
// Replace prodDialog: record the dialog and submit it with the given form.
function submitWith(c,form){
  vm.runInContext('globalThis.__dialogs=[]',c);
  c.__form=form;
  vm.runInContext('prodDialog=async(title,body,options={})=>{__dialogs.push(esc(title)+body);return options.onSubmit?options.onSubmit(globalThis.__form):null}',c);
}
function clean(html,label){assert.ok(!html.includes('<img'),label);assert.ok(!html.includes('"><script>'),label)}

const incident={id:'i"><script>',ruleId:'r',ruleName:hostile,targetName:hostile,metric:'deployment-unhealthy',status:'FIRING',severity:'critical',lastValue:1,peakValue:1,operator:'>=',threshold:1,
  startedAt:'t',assignee:hostile,assignedBy:hostile,acknowledgedAt:null,timeline:[{id:'n',at:'t',by:hostile,kind:'note',text:hostile}]};
const resolved={...incident,id:'i2',status:'RESOLVED',resolvedAt:'t2',resolvedBy:hostile,rootCause:hostile,resolution:'Resolved manually'};
const changes={incidentId:'i',since:'s',until:'u',dataPlaneId:hostile,deployments:[{id:'d1',application:hostile}],
  changes:[{source:'audit',time:'t',action:hostile,target:'d1',application:hostile,actor:hostile,outcome:'failure',detail:hostile},{source:'revision',time:'t',action:'deployment.configuration',revision:3,target:'d1',application:'Orders',actor:'ops',detail:hostile}]};
const inbox={time:'t',count:3,counts:{change:1,release:1,rollout:1},items:[
  {type:'change',id:'c1',title:hostile,detail:hostile,ticket:hostile,teamId:'technology-team',requestedBy:hostile,requestedAt:'t',approvals:0,requiredApprovals:2,risk:'high',applications:[hostile],environments:[hostile],
    approvePath:'/api/change-control/requests/c1/approve',rejectPath:'/api/change-control/requests/c1/reject',rejectNeedsReason:true},
  {type:'release',id:'rel-1',promotionId:'p1',title:hostile,detail:'',packageId:hostile,source:hostile,failedChecks:[hostile],approvals:0,requiredApprovals:1,environments:['production'],
    approvePath:'/api/production/promotions/p1/approve',rejectPath:'/api/production/promotions/p1/reject',rejectNeedsReason:false},
  {type:'rollout',id:'ro1',title:hostile,detail:hostile,approvePath:'/api/production/rollouts/ro1/promote',rejectPath:'/api/production/rollouts/ro1/abort',rejectLabel:'Abort',rejectNeedsReason:false}]};
const responses={
  '/api/production/notification-channels':[{id:'ch"><script>',name:hostile,type:'webhook',target:hostile,events:['alert','deployment'],minSeverity:'info',enabled:true,config:{signed:true}}],
  '/api/production/notification-deliveries':[{channelName:hostile,channelType:'webhook',title:hostile,eventKind:'deployment',severity:'info',status:'DELIVERED',attempts:1,queuedAt:'t'}],
  '/api/production/expiry':[{id:'e1',name:hostile,kind:'certificate',source:'manual',expiresAt:'x',daysRemaining:3,status:'EXPIRING',owner:hostile,warningDays:30,notes:hostile},
    {id:'service-account:s1',name:hostile,kind:'api-key',source:'service-account',expiresAt:'x',daysRemaining:3,status:'EXPIRING'}],
  '/api/production/alert-incidents/':incident,
  '/api/production/alert-incidents':[incident,resolved],
  '/api/change-control/inbox':inbox,
  '/api/change-control/requests/':{id:'c1',status:'PENDING_APPROVAL'},
  '/api/production/promotions/':{id:'p1',status:'APPROVED'},
  '/api/production/rollouts/':{id:'ro1',status:'WAITING_APPROVAL'},
};

test('channel picker offers the new event kinds; lifecycle kinds are opt-in',()=>{
  const c=context(undefined,responses);
  const kinds=vm.runInContext('PROD_EVENT_KINDS.map(x=>x[0])',c);
  for(const kind of ['change','release','report','deployment','drift','approval','expiry','agent'])assert.ok(kinds.includes(kind),kind);
  const defaults=vm.runInContext('PROD_DEFAULT_EVENTS',c);
  for(const kind of ['deployment','drift','approval','expiry','agent'])assert.ok(!defaults.includes(kind),kind);
  for(const kind of ['change','release','report'])assert.ok(defaults.includes(kind),kind);
});

test('channel rows escape values and the Events dialog saves subscriptions only',async()=>{
  const c=context(undefined,responses);
  const html=await vm.runInContext('PROD_RENDER.channels()',c);
  clean(html,'channels');assert.ok(html.includes('data-prod="channel-events"'));
  submitWith(c,fakeForm({minSeverity:'warning',enabled:true},{events:['agent','drift']}));
  await vm.runInContext("PROD_ACTIONS['channel-events']('ch\"><script>')",c);
  clean(vm.runInContext('__dialogs[0]',c),'dialog');
  const call=c.requested.find(x=>x.startsWith('PUT /api/production/notification-channels/'));
  assert.ok(call.includes('/subscriptions {"events":["agent","drift"],"minSeverity":"warning","enabled":true}'),call);
  assert.ok(call.includes(encodeURIComponent('ch"><script>')));
});

test('expiry items can be edited and renewed; managed credentials cannot',async()=>{
  const c=context(undefined,responses);
  const html=await vm.runInContext('PROD_RENDER.expiry()',c);
  clean(html,'expiry');
  assert.ok(html.includes('data-prod="expiry-edit" data-id="e1"'));
  assert.ok(!html.includes('data-id="service-account:s1"'),'service accounts are renewed in Governance');
  submitWith(c,fakeForm({name:'Partner TLS',kind:'certificate',expiresAt:'2027-06-01T10:00',warningDays:'14',owner:'ops',notes:'',certificatePem:''}));
  await vm.runInContext("PROD_ACTIONS['expiry-edit']('e1')",c);
  clean(vm.runInContext('__dialogs[0]',c),'edit dialog');
  const call=c.requested.find(x=>x.startsWith('PUT /api/production/expiry/e1 '));
  assert.ok(call,'PUT sent');const body=JSON.parse(call.slice('PUT /api/production/expiry/e1 '.length));
  assert.equal(body.name,'Partner TLS');assert.equal(body.warningDays,14);assert.ok(body.expiresAt.startsWith('2027-06-01'));assert.equal(body.certificatePem,null);
  await vm.runInContext("PROD_ACTIONS['expiry-edit']('service-account:s1')",c);
  assert.ok(!c.requested.some(x=>x.includes('PUT /api/production/expiry/service-account')));
});

test('the incidents tab is Technology-only, escapes values and offers lifecycle actions',async()=>{
  const c=context(undefined,responses);
  assert.ok(vm.runInContext("relTabs().map(x=>x[0])",c).includes('incidents'));
  const delivery=context({teamId:'payments',roles:['Application Manager']},responses);
  assert.ok(!vm.runInContext("relTabs().map(x=>x[0])",delivery).includes('incidents'));
  const html=await vm.runInContext('REL_RENDER.incidents()',c);
  clean(html,'incidents');assert.ok(html.includes('&lt;img'));
  assert.ok(c.requested.includes('/api/production/alert-incidents?status=FIRING&limit=300'));
  for(const action of ['incident-view','incident-ack','incident-assign','incident-note','incident-resolve'])assert.ok(html.includes(`data-rel="${action}"`),action);
  const firingButtons=vm.runInContext('relIncidentButtons',c)(incident);
  const resolvedButtons=vm.runInContext('relIncidentButtons',c)(resolved);
  assert.ok(firingButtons.includes('incident-resolve'));
  assert.ok(!resolvedButtons.includes('incident-resolve')&&!resolvedButtons.includes('incident-assign')&&resolvedButtons.includes('incident-note'));
  const view=vm.runInContext('relIncidentView',c)(resolved,changes);
  clean(view,'details');
  assert.ok(view.includes('What changed')&&view.includes('revision 3')&&view.includes('Root cause'));
  clean(vm.runInContext('relIncidentView',c)(incident,null),'details without changes');
});

test('incident actions call the incident endpoints',async()=>{
  const c=context(undefined,responses);
  await vm.runInContext('REL_RENDER.incidents()',c);
  submitWith(c,fakeForm({assignee:'Carol',comment:'on call',text:'DB restarted',rootCause:'Pool exhausted'}));
  const id=encodeURIComponent(incident.id);
  for(const action of ['incident-assign','incident-note','incident-resolve','incident-ack'])await vm.runInContext(`REL_ACTIONS['${action}'](${JSON.stringify(incident.id)})`,c);
  assert.ok(c.requested.includes(`POST /api/production/alert-incidents/${id}/assign {"assignee":"Carol","comment":"on call"}`));
  assert.ok(c.requested.includes(`POST /api/production/alert-incidents/${id}/notes {"text":"DB restarted"}`));
  assert.ok(c.requested.includes(`POST /api/production/alert-incidents/${id}/resolve {"rootCause":"Pool exhausted","comment":"on call"}`));
  assert.ok(c.requested.includes(`POST /api/production/alert-incidents/${id}/acknowledge {"comment":"on call"}`));
  for(const dialog of vm.runInContext('__dialogs',c))clean(dialog,'action dialog');
  vm.runInContext('globalThis.__dialogs=[]',c);
  await vm.runInContext(`REL_ACTIONS['incident-view'](${JSON.stringify(incident.id)})`,c);
  assert.ok(c.requested.includes(`/api/production/alert-incidents/${id}/changes`));
});

test('the approvals inbox escapes values and decides through the listed endpoints only',async()=>{
  const c=context({teamId:'payments',roles:['Release Approver']},responses);
  assert.ok(vm.runInContext("chgTabs().map(x=>x[0])",c).includes('inbox'),'every role sees the inbox');
  const html=await vm.runInContext('CHG_RENDER.inbox()',c);
  clean(html,'inbox');assert.ok(html.includes('&lt;img'));
  assert.ok(html.includes('Rollout wave')&&html.includes('Release')&&html.includes('Promote')&&html.includes('Abort'));
  assert.ok(html.includes('data-chg="inbox-approve" data-id="0"')&&html.includes('data-chg="change-open" data-id="c1"'));
  submitWith(c,fakeForm({comment:'looks good',rollback:true}));
  await vm.runInContext("CHG_HANDLERS['inbox-approve']('0')",c);
  await vm.runInContext("CHG_HANDLERS['inbox-approve']('1')",c);
  await vm.runInContext("CHG_HANDLERS['inbox-reject']('2')",c);
  assert.ok(c.requested.includes('POST /api/change-control/requests/c1/approve {"comment":"looks good"}'));
  assert.ok(c.requested.includes('POST /api/production/promotions/p1/approve {"comment":"looks good"}'));
  assert.ok(c.requested.includes('POST /api/production/rollouts/ro1/abort {"comment":"looks good","rollback":true}'));
  for(const dialog of vm.runInContext('__dialogs',c))clean(dialog,'decision dialog');
  // A tampered path is refused before any request.
  vm.runInContext("chg.inbox=[{type:'change',title:'x',approvePath:'/api/deployments/d1/undeploy'}]",c);
  const before=c.requested.length;
  await assert.rejects(vm.runInContext("CHG_HANDLERS['inbox-approve']('0')",c),/cannot be decided/);
  assert.equal(c.requested.length,before);
});
