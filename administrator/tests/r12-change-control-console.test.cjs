const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={},extra={}){
  const state={view:'changeControl',session,applications:[{packageId:'orders:1.0.0',applicationName:hostile,teamId:'technology-team'}],
    deployments:[{id:'d1',application:hostile,environment:'production',packageId:'orders:1.0.0',state:'RUNNING',teamId:'technology-team'}],dataPlanes:[],teams:[],...extra};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,teamName:x=>String(x||''),
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],getElementById:()=>null,visibilityState:'visible'},
    api:async url=>{requested.push(url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/change-control.js','utf8'),c);
  return c;
}
const summary={id:'c"><script>',title:hostile,ticket:hostile,status:'PENDING_APPROVAL',risk:'high',scheduledFor:'2026-12-20T10:00:00Z',requestedBy:hostile,
  approvals:1,requiredApprovals:2,actions:1,protected:true,applications:[hostile],environments:[hostile]};
const freeze={ruleId:'r',name:hostile,startsAt:'s',endsAt:'e',active:true,environments:[hostile],dataPlaneIds:[hostile],reason:hostile};
const packageDiff={from:{packageId:hostile},to:{packageId:hostile},sameApplication:true,metadata:{runtime:{from:hostile,to:hostile}},environments:{added:[],removed:[]},libraries:{added:[],removed:[],changed:[]},
  tasks:[{id:hostile,name:hostile,change:'changed',starter:true,activityCount:{from:1,to:2},activitiesAdded:[hostile],activitiesRemoved:[]}],unchangedTasks:0,
  properties:[{environment:'dev',key:hostile,change:'changed',secret:false,from:hostile,to:{nested:hostile}},{environment:'dev',key:'DB_PASSWORD',change:'changed',secret:true,from:null,to:null}],
  secrets:[{environment:'dev',added:[hostile],removed:[]}],files:[{path:hostile,category:'tasks',change:'added',sizeTo:3}],summary:{tasksChanged:1,propertiesChanged:2,filesChanged:1,secretChanges:1}};
const responses={
  '/api/change-control/overview':{policy:{protectedEnvironments:[hostile],requiredApprovals:2,unprotectedApprovals:0,requireTicket:true,ticketPattern:hostile,enforceDirectChanges:true},
    counts:{PENDING_APPROVAL:1},activeFreezes:[freeze],upcomingFreezes:[freeze],scheduled:[summary],awaitingApproval:[summary],maintenanceFreezeActive:false},
  '/api/change-control/requests':[summary],
  '/api/change-control/freeze-calendar/upcoming':[freeze],
  '/api/change-control/freeze-calendar':[{id:'r"><script>',name:hostile,summary:hostile,activeNow:true,enabled:true,environments:[hostile],dataPlaneIds:[],reason:hostile,createdBy:hostile}],
  '/api/change-control/releases/':{deploymentId:'d1',application:hostile,environment:hostile,dataPlaneId:hostile,state:'RUNNING',packageId:hostile,historyTruncated:true,
    revisions:[{revision:2,time:'t',action:hostile,actor:hostile,detail:hostile,state:{packageId:hostile,environment:hostile,instances:1},changed:[hostile],current:true,rollbackable:false},
      {revision:1,time:'t',action:'application.deploy',actor:'a',state:{packageId:'orders:1.0.0'},changed:['packageId'],current:false,rollbackable:true}],
    versions:[{packageId:hostile,since:'t',revision:1,by:hostile}],changeRequests:[summary],rollouts:[{id:'x',name:hostile,status:'SUCCEEDED',previousPackageId:hostile,targetPackageId:hostile}]},
  '/api/change-control/conflicts':{checkedAt:hostile,portConflicts:[{dataPlaneId:hostile,port:8080,severity:'conflict',detail:hostile,deployments:[{application:hostile,environment:hostile,state:'RUNNING',key:hostile}]}],
    duplicatePlacements:[{dataPlaneId:hostile,application:hostile,environment:hostile,deployments:[{packageId:hostile,state:'RUNNING'}]}]},
  '/api/change-control/policy':{protectedEnvironments:[hostile],requiredApprovals:2,unprotectedApprovals:0,allowSelfApproval:false,requireTicket:true,ticketPattern:'"><script>',enforceDirectChanges:false,maxScheduleDays:90},
};
function clean(html,label){assert.ok(!html.includes('<img'),label);assert.ok(!html.includes('"><script>'),label)}

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("chg.release.deploymentId='d1'",c);
  for(const tab of ['overview','changes','calendar','releases','compare','conflicts','policy']){
    const html=await vm.runInContext(`CHG_RENDER.${tab}()`,c);
    clean(html,tab);
    if(!['compare'].includes(tab))assert.ok(html.includes('&lt;img')||tab==='policy',tab);
  }
});

test('managers see change and rollback actions; viewers only read',async()=>{
  const manager=context({teamId:'payments',roles:['Application Manager']},responses);
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  assert.ok((await vm.runInContext('CHG_RENDER.changes()',manager)).includes('data-chg="change-new"'));
  assert.ok(!(await vm.runInContext('CHG_RENDER.changes()',viewer)).includes('data-chg="change-new"'));
  vm.runInContext("chg.release.deploymentId='d1'",manager);vm.runInContext("chg.release.deploymentId='d1'",viewer);
  const managed=await vm.runInContext('CHG_RENDER.releases()',manager);
  assert.ok(managed.includes('data-chg="release-rollback" data-id="1"'));
  assert.ok(!managed.includes('data-chg="release-rollback" data-id="2"'),'the latest revision is not a rollback target');
  assert.ok(!(await vm.runInContext('CHG_RENDER.releases()',viewer)).includes('release-rollback'));
  // Freeze rules and the policy tab are Technology-only to edit.
  assert.ok(!(await vm.runInContext('CHG_RENDER.calendar()',manager)).includes('data-chg="freeze-new"'));
  assert.ok((await vm.runInContext('CHG_RENDER.calendar()',context(undefined,responses))).includes('data-chg="freeze-new"'));
  assert.ok(!vm.runInContext('chgTabs().map(t=>t[0])',manager).includes('policy'));
});

test('diffs and comparisons never render secret values and escape nested values',()=>{
  const c=context(undefined,responses);
  const html=vm.runInContext(`chgRenderPackageDiff(${JSON.stringify(packageDiff)})`,c);
  clean(html,'package diff');assert.ok(html.includes('secret value hidden'));assert.ok(html.includes('&quot;nested&quot;'));
  const envs={environments:['dev','production'],summary:{properties:3},properties:[
    {key:'region',values:{dev:{value:'eu',type:'string'},production:{value:'',type:'string'}},missingIn:[],blankIn:['production'],differs:true,secret:false,types:['string']},
    {key:hostile,values:{dev:{value:hostile,type:'string'},production:null},missingIn:['production'],blankIn:[],differs:false,secret:false,types:['string']},
    {key:'DB_PASSWORD',values:{dev:{value:null,type:'password'},production:{value:null,type:'password'}},missingIn:[],blankIn:[],differs:false,secret:true,types:['password']}],
    deployments:[{application:hostile,environment:'production',dataPlaneId:'p',state:'RUNNING',requiredSecrets:['DB_PASSWORD'],missingSecrets:[hostile]}]};
  const table=vm.runInContext(`chgRenderEnvironments(${JSON.stringify(envs)})`,c);
  clean(table,'environments');
  assert.ok(table.includes('>missing<'));assert.ok(table.includes('>blank<'));assert.ok(table.includes('value hidden'));
  const plan=vm.runInContext(`chgRenderPlan(${JSON.stringify({actions:[{index:0,action:'restart',summary:hostile,application:hostile,environment:'production',protected:true,eligible:false,problems:[hostile],warnings:[hostile]}],eligible:0,blocked:1,warnings:1,requiredApprovals:2,protected:true,ticketRequired:true,evaluatedFor:'t'})})`,c);
  clean(plan,'plan');assert.ok(plan.includes('Blocked'));assert.ok(plan.includes('2 approval(s) required'));
});

test('the release history and change filters are sent as query strings',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("chg.status='PENDING_APPROVAL,APPROVED,EXECUTING'",c);
  await vm.runInContext('CHG_RENDER.changes()',c);
  assert.ok(c.requested.includes('/api/change-control/requests?status=PENDING_APPROVAL%2CAPPROVED%2CEXECUTING&limit=300'),c.requested.join('\n'));
  vm.runInContext("chg.release.deploymentId='d/1'",c);
  await vm.runInContext('CHG_RENDER.releases()',c).catch(()=>{});
  assert.ok(c.requested.includes('/api/change-control/releases/d%2F1'));
});

test('the view is registered for render and page metadata',()=>{
  const c=context(undefined,responses);
  assert.equal(c.pageMeta.changeControl[1],'Change control');
  c.state.view='other';assert.equal(vm.runInContext('render()',c),'base');
});
