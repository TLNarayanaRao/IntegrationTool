const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'runtimeOps',session,applications:[],deployments:[],dataPlanes:[],teams:[]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{requested.push(url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/runtime-ops.js','utf8'),c);
  return c;
}
const intake=[{deploymentId:'d1',application:hostile,environment:'prod',state:'RUNNING',dataPlaneId:hostile,revision:2,updatedBy:hostile,
  effectiveRevision:3,appliedRevision:2,applied:false,supported:true,agentLastSeenSeconds:500,history:[],
  starters:[{taskId:'t"><script>',taskName:hostile,kind:'message',eventType:hostile,settings:{paused:true},
    effective:{paused:true,reason:hostile,maxConcurrent:4,ratePerMinute:60,breaker:{failureThreshold:5,cooldownSeconds:30}},
    status:{breaker:'OPEN',waitingFor:hostile,inFlight:1,admitted:2,rejected:3,failed:4}}]}];
const responses={
  '/api/runtime-ops/intake':intake,
  '/api/runtime-ops/failed-jobs':{total:1,offset:0,limit:50,byStatus:{NEW:1},items:[{id:'j"><script>',deploymentId:'d1',taskId:'t',taskName:hostile,application:hostile,
    environment:'prod',kind:'message',starterType:hostile,status:'NEW',fault:{message:hostile,faultCode:hostile,activityId:hostile},correlationId:hostile,replays:[]}]},
  '/api/runtime-ops/schedules':[{deploymentId:'d1',application:hostile,environment:'prod',supported:true,pauseDuringMaintenance:true,maintenanceActive:true,
    timers:[{taskId:'n',taskName:hostile,kind:'timer',paused:true,pauseReason:hostile,pausedBy:hostile,effectivePaused:true,pausedBecause:hostile,
      nextBlackout:{name:hostile,startsAt:'2026-12-19T00:00:00Z',endsAt:'2026-12-19T01:00:00Z',active:true}}],
    blackouts:[{id:'b',name:hostile,type:'daily',dailyStart:'22:00',dailyEnd:'02:00',days:[0,6],starterIds:[hostile],reason:hostile}]}],
  '/api/runtime-ops/runbooks':[{id:'r',name:hostile,description:hostile,steps:[hostile],ruleIds:['x'],automatic:true,enabled:true,actions:[{type:'pause-intake',kinds:['message']}]}],
  '/api/runtime-ops/runbook-runs':[{runbookName:hostile,trigger:'alert',status:'SUCCEEDED',actions:[{type:'pause-intake',status:hostile}],by:hostile,reason:hostile}],
  '/api/runtime-ops/capacity':{window:'1h',hostMetrics:false,planes:[{id:'p',name:hostile,status:'ONLINE',deployments:1,running:1,agentMode:hostile,
    jobs:{jobs:3,failed:1,errorRatePercent:33.3,p50Ms:10,p95Ms:1500,p99Ms:2000},trend:[{start:'s',jobs:2,failed:1,p95Ms:10},{start:'t',jobs:'1;background:url(x)',failed:0}],
    queue:{inFlight:1,startersWaiting:0,openFailedJobs:2,pendingCommands:1,breakersOpen:[hostile]}}],
    deployments:[{id:'d1',application:hostile,environment:'prod',dataPlaneId:'p',state:'RUNNING',metricsEnabled:false,jobs:{jobs:0},queue:{inFlight:0,openFailedJobs:0}}]},
  '/api/runtime-ops/commands':[{id:'c"><script>',spec:{taskId:hostile},application:hostile,origin:{kind:hostile},status:'QUEUED',dataPlaneId:hostile,createdBy:{name:hostile},reason:hostile,result:{message:hostile}}],
  '/api/runtime-ops/stores':[{deploymentId:'d1',application:hostile,environment:'prod',dataPlaneId:hostile,agentLastSeenSeconds:1,statusAgeSeconds:2,
    stores:[{name:hostile,active:false,maxAttempts:4,failAction:'move',failStore:hostile,reason:hostile,waiting:3,failed:1,inDelivery:0,oldestAt:'2026-12-19T00:00:00Z'}],
    golden:[{domain:hostile,records:2,quarantined:1}],endpoints:[{endpoint:hostile,error:hostile,failures:2,retryInSeconds:5,instanceId:hostile}]}],
  '/api/runtime-ops/overview':{deployments:1,openFailedJobs:2,pausedStarters:1,openBreakers:1,pendingCommands:0},
};

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  for(const tab of ['overview','failed','intake','schedules','stores','golden','runbooks','capacity','commands']){
    const html=await vm.runInContext(`ROPS_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);assert.ok(!html.includes('url(x)'),tab);
    if(tab!=='overview')assert.ok(html.includes('&lt;img'),tab);
  }
});

test('operator actions appear for managers only',async()=>{
  const manager=context({teamId:'payments',roles:['Application Manager']},responses);
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  const managed=await vm.runInContext('ROPS_RENDER.failed()',manager);
  assert.ok(managed.includes('data-rops="job-replay"'));assert.ok(managed.includes('data-rops="jobs-replay-selected"'));
  const viewed=await vm.runInContext('ROPS_RENDER.failed()',viewer);
  assert.ok(!viewed.includes('data-rops="job-replay"'));assert.ok(!viewed.includes('data-rops-select'));
  assert.ok(viewed.includes('data-rops="job-view"'));
  const intakeViewer=await vm.runInContext('ROPS_RENDER.intake()',viewer);
  assert.ok(!intakeViewer.includes('data-rops="intake-edit"'));assert.ok(intakeViewer.includes('data-rops="intake-history"'));
  const commands=await vm.runInContext('ROPS_RENDER.commands()',manager);
  assert.ok(commands.includes('data-rops="command-cancel"'));
});

test('message and record content is escaped, and only managers see the actions',async()=>{
  const c=context(undefined,responses);
  const views={browse:{items:[{id:hostile,messageKey:hostile,state:hostile,attempts:1,error:hostile,origin:hostile,preview:hostile}],total:1},
    quarantine:{items:[{id:'q',source:hostile,sourceId:hostile,reason:hostile,preview:hostile,candidates:[{goldenId:hostile,preview:hostile}]}],total:1},
    golden:{items:[{goldenId:hostile,preview:hostile,version:1,sources:[{source:hostile,sourceId:hostile}]}],total:1}};
  for(const [action,result] of Object.entries(views)){
    const tab=action==='browse'?'stores':'golden';
    c.view={deploymentId:'d1',tab,action,name:hostile,offset:0,limit:25,q:hostile,result};
    const html=await vm.runInContext(`rops.storeView=view;ROPS_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),action);assert.ok(html.includes('&lt;img'),action);assert.ok(html.includes('data-rops="store-close"'),action);
  }
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  assert.ok(!/data-rops="store-/.test(await vm.runInContext('ROPS_RENDER.stores()',viewer)));
  assert.ok(!/data-rops="(golden|quarantine)-/.test(await vm.runInContext('ROPS_RENDER.golden()',viewer)));
});

test('a store request waits for the answer of the application',async()=>{
  const c=context(undefined,responses);let polls=0;
  c.setTimeout=resolve=>resolve();
  c.prodJson=async(url,body)=>{c.sent={url,body};return {commandId:'c/1'}};
  c.api=async url=>{assert.equal(url,'/api/runtime-ops/stores/results/c%2F1');return ++polls<3?{status:'QUEUED',finished:false}:{status:'SUCCEEDED',finished:true,output:{total:0,items:[]}}};
  assert.equal((await vm.runInContext("ropsStoreCall('d1',{action:'browse',storeName:'s'})",c)).total,0);
  assert.equal(polls,3);assert.equal(c.sent.url,'/api/runtime-ops/stores/d1/actions');
  c.api=async()=>({status:'FAILED',finished:true,message:'Message store s does not exist'});
  await assert.rejects(vm.runInContext("ropsStoreCall('d1',{action:'browse',storeName:'s'})",c),/does not exist/);
});

test('intake shows pending application, controls and offline agents',async()=>{
  const html=await vm.runInContext('ROPS_RENDER.intake()',context(undefined,responses));
  assert.ok(html.includes('Pending: engine at 2, desired 3'));
  assert.ok(html.includes('max 4 concurrent'));assert.ok(html.includes('60/min'));
  assert.ok(html.includes('agent last seen 500 s ago'));
});

test('the failed-jobs filter is sent as a query string',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("Object.assign(rops.jobs,{deploymentId:'d1',deadLetter:true,q:'order 42',offset:50})",c);
  await vm.runInContext('ROPS_RENDER.failed()',c);
  assert.ok(c.requested.includes('/api/runtime-ops/failed-jobs?deploymentId=d1&deadLetter=true&q=order+42&offset=50&limit=50'),c.requested.join('\n'));
});

test('ids with slashes are split once and trend bars only carry numbers',async()=>{
  const c=context(undefined,responses);
  assert.deepEqual(Array.from(vm.runInContext("ropsSplit('dep/job/x')",c)),['dep','job/x']);
  const html=await vm.runInContext('ROPS_RENDER.capacity()',c);
  assert.ok(html.includes('--h:100%'));assert.ok(html.includes('--h:0%'));
  assert.ok(html.includes('Host CPU, memory and disk are visible to the Technology Team only'));
});

test('the runtime operations view wraps the previous renderer',()=>{
  const c=context();c.state.view='applications';
  assert.equal(vm.runInContext('render()',c),'base');
  assert.ok(vm.runInContext('pageMeta.runtimeOps[1]',c).includes('Runtime operations'));
  assert.ok(vm.runInContext('pageMeta.production[1]',c).includes('Rollouts'));
});

test('the console is registered in index.html and visible to delivery teams',()=>{
  const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');
  assert.ok(html.includes('data-view="runtimeOps"'));
  assert.ok(html.indexOf('/production.js')<html.indexOf('/runtime-ops.js'),'runtime-ops.js reuses production.js dialogs');
  assert.ok(html.includes('/runtime-ops.css'));
  assert.ok(fs.readFileSync(__dirname+'/../web/admin.js','utf8').includes("'production','runtimeOps'"));
});
