const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'reliability',session,applications:[],deployments:[{id:'d1',application:hostile,environment:hostile,state:'RUNNING'}],dataPlanes:[{id:'remote',name:hostile}],
    teams:[{id:'technology-team',name:'Technology',status:'ACTIVE'}]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,location:{origin:'https://cp.test'},
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},confirm:()=>true,
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async(url,options)=>{requested.push(options?.method?`${options.method} ${url} ${options.body||''}`:url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/reliability.js','utf8'),c);
  return c;
}
const card={deploymentId:'d"><script>',application:hostile,environment:hostile,dataPlaneId:hostile,state:'RUNNING',health:hostile,packageId:hostile,score:42,grade:'D',evaluatedAt:hostile,
  factors:[{area:'alerts',penalty:20,severity:'critical',detail:hostile,hint:hostile}],history:[{date:hostile,min:40,last:42}]};
const impact={kind:'deployment',action:'stop',subject:hostile,risk:'HIGH',reasons:[hostile],targets:[{id:'d1',application:hostile,environment:hostile,state:'RUNNING'}],hiddenTargets:1,
  sharedEndpoints:[{id:'e1',key:hostile,status:'DOWN',alsoUsedBy:[{id:'d2',application:hostile,environment:'dev',state:'RUNNING'}],otherTeamDeployments:2}],
  machines:[{id:hostile,status:hostile,otherRunningDeployments:1}],neighbours:[],hiddenNeighbours:0,slos:[{name:hostile,status:'AT_RISK',errorBudget:{remainingPercent:3}}],
  firingAlerts:[{ruleName:hostile,severity:'critical',targetName:hostile}],freezes:[{name:hostile,until:hostile}],maintenanceWindows:[],statusComponents:[{pageId:'p',page:hostile,component:hostile,status:'degraded'}],
  apiConsumers:[{id:'c',name:hostile}],onCall:{name:hostile,firstLevel:{targets:[{onCall:hostile,name:hostile}]}}};
const schedule={id:'s"><script>',name:hostile,teamId:'technology-team',shiftHours:24,members:[{name:hostile,channelId:'ch'}],overrides:[],startsAt:'2026-01-01T00:00:00Z',
  onCallNow:{name:hostile,contact:hostile,until:hostile,override:true}};
const responses={
  '/api/reliability/scorecards/':card,
  '/api/reliability/scorecards':{evaluatedAt:'x',summary:{deployments:2,scored:1,average:42,grades:{A:0,B:0,C:0,D:1,F:0},needsAttention:1},
    scorecards:[card,{...card,deploymentId:'stopped',score:null,grade:'N/A',factors:[],note:hostile}]},
  '/api/reliability/dependencies':{time:'x',count:1,shared:1,down:1,endpoints:[{id:'e"><script>',key:hostile,status:'DOWN',environments:[hostile],tlsDaysRemaining:3,sharedBy:3,
    usedBy:[{id:'d1',application:hostile,environment:hostile,state:'RUNNING'}],otherTeamDeployments:2}]},
  '/api/reliability/impact':impact,
  '/api/reliability/oncall/pages':[{at:hostile,severity:'critical',ruleName:hostile,targetName:hostile,level:2,repeat:1,targets:[{onCall:hostile,name:hostile}],deliveryIds:['x'],note:hostile},
    {at:'y',source:'manual',by:hostile,message:hostile,severity:'warning',targets:[],deliveryIds:[],suppressed:true}],
  '/api/reliability/oncall':{time:'x',schedules:[schedule],policies:[{id:'p1',name:hostile,priority:5,enabled:true,severities:['critical'],environments:[hostile],teamIds:[],
    levels:[{afterMinutes:0,targets:[{type:'schedule',id:'s"><script>'}]}],repeatLastLevelMinutes:5,levelsNow:[{level:1,afterMinutes:0,targets:[{type:'schedule',name:hostile,onCall:hostile}]}]}]},
  '/api/reliability/status-pages/':{id:'p1',name:hostile,environment:hostile,description:hostile,status:'major-outage',evaluatedAt:'x',
    components:[{name:hostile,description:hostile,status:'degraded',uptimePercent:99.1,days:[{date:hostile,uptimePercent:50},{date:'d',uptimePercent:null}],deployments:[{application:hostile,state:'RUNNING',status:'degraded'}]}],
    notices:[{id:'n1',title:hostile,impact:'major',status:'investigating',updates:[{at:'t',status:'investigating',by:hostile,message:hostile}]}]},
  '/api/reliability/status-pages':[{id:'p"><script>',name:hostile,environment:hostile,teamId:hostile,status:'partial-outage',componentCount:2,openNotices:1,publicLink:true,components:[]},
    {id:'p2',name:'Ops',environment:'prod',teamId:null,status:'operational',componentCount:0,openNotices:0,publicLink:false,components:[{name:'x'}]}],
};

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  for(const tab of ['scorecards','impact','oncall','status']){
    const html=await vm.runInContext(`REL_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);
    assert.ok(html.includes('&lt;img'),tab);
  }
});

test('impact, scorecard and status dialogs escape values',async()=>{
  const c=context(undefined,responses);
  for(const html of [vm.runInContext('relImpactHtml',c)(impact),vm.runInContext('relScoreDetails',c)(card),vm.runInContext('relStatusView',c)(responses['/api/reliability/status-pages/'])]){
    assert.ok(!html.includes('<img'));assert.ok(html.includes('&lt;img'));
  }
  const status=vm.runInContext('relStatusView',c)(responses['/api/reliability/status-pages/']);
  assert.ok(status.includes('data-rel="notice-update"'),'open notices can be updated');
  assert.ok(status.includes('class="bad"')&&status.includes('class="none"'),'uptime bars by level');
  assert.ok(vm.runInContext("relStatus('x\" onclick=1')",c).includes('class="rel-status unknown"'));
  assert.ok(vm.runInContext("relGrade('Z\"')",c).startsWith('<span class="rel-grade ">'));
});

test('viewers and delivery teams get no management actions',async()=>{
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  const oncall=await vm.runInContext('REL_RENDER.oncall()',viewer);
  const status=await vm.runInContext('REL_RENDER.status()',viewer);
  for(const action of ['oncall-new','oncall-edit','oncall-delete','oncall-page','policy-new','policy-edit','oncall-route'])assert.ok(!oncall.includes(`data-rel="${action}"`),action);
  for(const action of ['status-new','status-edit','status-share','status-unshare','status-delete','status-notice'])assert.ok(!status.includes(`data-rel="${action}"`),action);
  assert.ok(!oncall.includes('Escalation policies'));
  const owner=context(undefined,responses);
  const ownerOncall=await vm.runInContext('REL_RENDER.oncall()',owner);
  for(const action of ['oncall-new','oncall-page','policy-new','policy-edit','oncall-route'])assert.ok(ownerOncall.includes(`data-rel="${action}"`),action);
  const ownerStatus=await vm.runInContext('REL_RENDER.status()',owner);
  assert.ok(ownerStatus.includes('data-rel="status-unshare"'));assert.ok(ownerStatus.includes('Rotate link'));assert.ok(ownerStatus.includes('Share link'));
  const impactTab=await vm.runInContext('REL_RENDER.impact()',viewer);
  assert.ok(!impactTab.includes('A machine outage'),'machine outages are a Technology analysis');
});

test('filters are sent as query parameters',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("rel.score={environment:'prod',grade:'F'};rel.deps={environment:'qa',sharedOnly:true}",c);
  await vm.runInContext('REL_RENDER.scorecards()',c);await vm.runInContext('REL_RENDER.impact()',c);
  assert.ok(c.requested.includes('/api/reliability/scorecards?environment=prod&grade=F'));
  assert.ok(c.requested.includes('/api/reliability/dependencies?environment=qa&sharedOnly=true'));
});

test('schedule, policy and page forms parse into API payloads',()=>{
  const c=context(undefined,responses);
  vm.runInContext("rel.cache.channels=[{id:'ch1',name:'Alice mail'}];rel.cache.oncall={schedules:[{id:'s1',name:'Primary'}]}",c);
  const form=values=>({elements:Object.fromEntries(Object.entries(values).map(([k,v])=>[k,{value:v,checked:v===true}])),querySelectorAll:selector=>(values.__checked||[]).map(value=>({value}))});
  const schedule=vm.runInContext('relSchedulePayload',c)(form({name:'Primary',teamId:'technology-team',startsAt:'2026-01-01T09:00',shiftHours:'24',
    members:'Alice | Alice mail | +1 555\nBob',overrides:'Carol | 2026-01-02T00:00:00Z | 2026-01-03T00:00:00Z | ch1'}));
  assert.deepEqual(JSON.parse(JSON.stringify(schedule.members)),[{name:'Alice',channelId:'ch1',contact:'+1 555'},{name:'Bob',channelId:null,contact:''}]);
  assert.equal(schedule.overrides[0].channelId,'ch1');assert.equal(schedule.shiftHours,24);
  assert.throws(()=>vm.runInContext('relSchedulePayload',c)(form({members:'Dan | Nope'})),/Unknown notification channel/);
  const policy=vm.runInContext('relPolicyPayload',c)(form({name:'P',priority:'',levels:'0: schedule:Primary\n15: schedule:s1, channel:Alice mail',environments:'prod, qa',teamIds:'',repeatLastLevelMinutes:'5',enabled:true,__checked:['critical']}));
  assert.deepEqual(JSON.parse(JSON.stringify(policy.levels)),[{afterMinutes:0,targets:[{type:'schedule',id:'s1'}]},{afterMinutes:15,targets:[{type:'schedule',id:'s1'},{type:'channel',id:'ch1'}]}]);
  assert.deepEqual([...policy.environments],['prod','qa']);assert.equal(policy.priority,100);assert.deepEqual([...policy.severities],['critical']);
  assert.throws(()=>vm.runInContext('relPolicyPayload',c)(form({levels:'0: team:x'})),/schedule:<name>/);
  const page=vm.runInContext('relPagePayload',c)(form({name:'Ops',environment:'prod',description:'',teamId:'',components:'Order intake: Orders, order-validation'}));
  assert.deepEqual(JSON.parse(JSON.stringify(page.components)),[{name:'Order intake',applications:['Orders','order-validation']}]);
  assert.equal(page.teamId,null);
});

test('actions call the API with the right method',async()=>{
  const c=context(undefined,responses);
  vm.runInContext('prodDialog=async(title,body)=>{globalThis.__dialog=esc(title)+body;return null}',c);
  await vm.runInContext("REL_ACTIONS['impact-endpoint']('e1')",c);
  assert.ok(c.requested.some(x=>x.startsWith('POST /api/reliability/impact {"endpointId":"e1"}')));
  assert.ok(!vm.runInContext('globalThis.__dialog',c).includes('<img'));
  await vm.runInContext("REL_ACTIONS['status-unshare']('p1')",c);
  assert.ok(c.requested.includes('DELETE /api/reliability/status-pages/p1/public-link '));
  await vm.runInContext("REL_ACTIONS['score-details']('d1')",c);
  assert.ok(c.requested.includes('/api/reliability/scorecards/d1'));
});

test('the view is registered in index.html and visible to delivery teams',()=>{
  const c=context();
  assert.equal(c.pageMeta.reliability[1],'Reliability');
  vm.runInContext("state.view='other'",c);
  assert.equal(vm.runInContext('render()',c),'base');
  const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');
  assert.ok(html.includes('data-view="reliability"'));
  assert.ok(html.indexOf('/reliability.js')>html.indexOf('/production.js'));
  assert.ok(html.includes('/reliability.css'));
  assert.ok(fs.readFileSync(__dirname+'/../web/admin.js','utf8').includes("'reliability'"));
});
