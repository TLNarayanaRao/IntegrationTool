const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'insight',session,applications:[],deployments:[{id:'d1',application:hostile,environment:'prod',state:'RUNNING'}],dataPlanes:[],teams:[]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,clearInterval(){},setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{requested.push(url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/insight-hub.js','utf8'),c);
  return c;
}
const series=[{start:'s',jobs:2,failed:1,perMinute:1,avgMs:5,p95Ms:9},{start:'t',jobs:'1;background:url(x)',failed:0,p95Ms:null}];
const responses={
  '/api/insight/executions':{total:2,offset:0,limit:50,truncated:false,visibleDeployments:2,trackedDeployments:1,items:[
    {source:'timing',deploymentId:'d1"><script>',correlationId:hostile,taskId:hostile,application:hostile,environment:hostile,dataPlaneId:hostile,status:'FAILED',
     lastActivityAt:'2026-12-19T00:00:00Z',firstActivityAt:'2026-12-18T00:00:00Z',activityCount:3,activityTimeMs:1500,failedJob:{id:'j',status:hostile,faultCode:hostile}},
    {source:'failed-job',deploymentId:'d1',correlationId:'c2',taskId:'t',application:'a',status:'FAILED',activityCount:0}]},
  '/api/insight/logs':{total:1,truncated:false,scannedLines:4,levels:{ERROR:1},time:'x',sources:[{application:hostile,environment:'prod',instanceId:hostile,kind:'worker-log',lines:4}],
    entries:[{id:'e1',time:'2026-12-19T00:00:00Z',level:'ERROR',application:hostile,instanceId:hostile,correlationId:hostile,message:hostile,raw:hostile}]},
  '/api/insight/dashboard':{window:'24h',totals:{jobs:3,failed:1,errorRatePercent:33.3,p50Ms:1,p95Ms:2,p99Ms:3,perMinute:0.1},series,metricsEnabled:1,visibleDeployments:2,
    deployments:[{id:'d1',application:hostile,environment:'prod',dataPlaneId:hostile,state:'RUNNING',health:hostile,metricsEnabled:true,openFailedJobs:1,perMinute:1,
      jobs:{jobs:3,failed:1,errorRatePercent:33.3},series}],tasks:[{taskId:hostile,jobs:1,failed:0,errorRatePercent:0,p50Ms:1,p95Ms:1,maxMs:1}]},
  '/api/insight/topology':{dataPlanes:[{id:'p"><script>',name:hostile,status:'ONLINE'}],
    deployments:[{id:'d1',application:hostile,environment:'prod',dataPlaneId:'p"><script>',state:'RUNNING',health:'HEALTHY',instances:1,desiredInstances:1,packageRead:true,
      starters:[{taskId:'t',name:hostile,kind:'message',eventType:hostile,live:{inFlight:2,breaker:'OPEN'}}],resources:[{id:'r',name:hostile,type:'http',endpointIds:['e"><x'],setAtDeployTime:false},{id:'v',name:hostile,type:'http',endpointIds:[],setAtDeployTime:true}]}],
    endpoints:[{id:'e"><x',key:hostile,host:hostile,port:443,scheme:'https',resourceTypes:[hostile],status:'UP',check:{latencyMs:3,tls:{daysRemaining:20}},deployments:['d1']}]},
  '/api/insight/endpoints':{timeoutSeconds:3,intervalSeconds:0,canCheck:true,byStatus:{DOWN:1},endpoints:[{id:'e1',key:hostile,resourceTypes:[hostile],applications:[hostile],status:'DOWN',checkable:true,
    check:{error:hostile,latencyMs:4,address:hostile,checkedAt:'x',tls:{verified:false,error:hostile}},history:[{status:'DOWN"><b',checkedAt:'x',latencyMs:1}]}]},
  '/api/insight/report-schedules':[{id:'s1',name:hostile,frequency:'weekly',weekday:2,hourUtc:7,enabled:true,nextRunAt:'x',lastStatus:'GENERATED',lastError:hostile,createdBy:hostile,technology:true,channelIds:['c']}],
  '/api/insight/reports?':[{id:'r1',name:hostile,trigger:'schedule',by:hostile,since:'a',until:'b',generatedAt:'c',totals:{jobs:2,successPercent:50,slosBreached:1}}],
  '/api/insight/reports/usage':{totals:{jobs:2,failed:1,successPercent:50,slosBreached:1},deployments:[{application:hostile,environment:'prod',dataPlaneId:hostile,metricsEnabled:true,jobs:2,failed:1,successPercent:50,
    p50Ms:1,p95Ms:2,p99Ms:3,jobsPerHour:1,availabilityPercent:99,openFailedJobs:0,slos:[{name:hostile,objectivePercent:99,met:false}]}]},
};

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  vm.runInContext('ih.cache.reportRequested=true',c);
  for(const tab of ['executions','logs','dashboards','topology','endpoints','reports']){
    const html=await vm.runInContext(`IH_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);assert.ok(!html.includes('"><x'),tab);
    assert.ok(!html.includes('url(x)'),tab);assert.ok(html.includes('&lt;img'),tab);
  }
});

test('operator actions appear for managers only',async()=>{
  const manager=context({teamId:'payments',roles:['Application Manager']},responses);
  const viewer=context({teamId:'payments',roles:['Application Viewer']},{...responses,'/api/insight/endpoints':{...responses['/api/insight/endpoints'],canCheck:false}});
  const managed=await vm.runInContext('IH_RENDER.reports()',manager);
  assert.ok(managed.includes('data-ih="schedule-new"'));assert.ok(managed.includes('data-ih="schedule-run"'));
  const viewed=await vm.runInContext('IH_RENDER.reports()',viewer);
  assert.ok(!viewed.includes('data-ih="schedule-new"'));assert.ok(!viewed.includes('data-ih="schedule-delete"'));
  assert.ok(viewed.includes('data-ih="report-download"'));
  assert.ok(!(await vm.runInContext('IH_RENDER.endpoints()',viewer)).includes('data-ih="endpoint-check"'));
  assert.ok((await vm.runInContext('IH_RENDER.endpoints()',manager)).includes('data-ih="endpoint-check"'));
  assert.ok(!(await vm.runInContext('IH_RENDER.topology()',viewer)).includes('endpoint-check-all'));
});

test('filters are sent as query strings',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("Object.assign(ih.exec,{correlationId:'order 42',status:'failed',offset:50})",c);
  await vm.runInContext('IH_RENDER.executions()',c);
  assert.ok(c.requested.includes('/api/insight/executions?correlationId=order+42&status=failed&offset=50&limit=50'),c.requested.join('\n'));
  vm.runInContext("Object.assign(ih.logs,{level:'ERROR',q:'timeout',deploymentId:'d1'})",c);
  await vm.runInContext('IH_RENDER.logs()',c);
  assert.ok(c.requested.includes('/api/insight/logs?deploymentId=d1&level=ERROR&q=timeout&limit=300'),c.requested.join('\n'));
  vm.runInContext("Object.assign(ih.dash,{window:'7d',deploymentId:'d1'})",c);
  await vm.runInContext('IH_RENDER.dashboards()',c);
  assert.ok(c.requested.includes('/api/insight/dashboard?window=7d&deploymentId=d1'));
});

test('charts only carry numbers and have a text alternative',async()=>{
  const html=await vm.runInContext('IH_RENDER.dashboards()',context(undefined,responses));
  assert.ok(html.includes('role="img"'));assert.ok(html.includes('Data table'));
  assert.ok(html.includes('--h:100%'));assert.ok(html.includes('--h:0%'));
  assert.ok(!html.includes('NaN'));
});

test('the insight view wraps the previous renderer and is registered',()=>{
  const c=context();c.state.view='applications';
  assert.equal(vm.runInContext('render()',c),'base');
  assert.ok(vm.runInContext('pageMeta.insight[1]',c).includes('Insight hub'));
  const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');
  assert.ok(html.includes('data-view="insight"'));assert.ok(html.includes('/insight-hub.css'));
  assert.ok(html.indexOf('/production.js')<html.indexOf('/insight-hub.js'),'insight-hub.js reuses production.js dialogs');
  assert.ok(fs.readFileSync(__dirname+'/../web/admin.js','utf8').includes("'insight'"),'visible to delivery teams');
});
