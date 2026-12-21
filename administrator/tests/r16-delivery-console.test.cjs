const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'delivery',session,applications:[],deployments:[],dataPlanes:[],teams:[{id:'technology-team',name:'Technology',status:'ACTIVE'}]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,location:{origin:'https://cp.test'},
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},confirm:()=>true,
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{requested.push(url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/delivery.js','utf8'),c);
  return c;
}
const summary={deployments:3,firstDeployments:1,perDay:0.1,perWeek:0.7,leadTimeHours:{median:5,p90:9,samples:3},changeFailureRatePercent:33.3,failedChanges:1,
  timeToRestoreHours:{median:0.5,samples:1},bands:{deploymentFrequency:'medium',leadTimeHours:'elite',changeFailureRatePercent:hostile,timeToRestoreHours:'elite',overall:'low'}};
const release={id:'r"><script>',packageId:hostile,environment:hostile,applicationName:hostile,application:hostile,mode:hostile,stage:hostile,status:'IN_PROGRESS',message:hostile,
  createdBy:{name:hostile},createdAt:hostile,source:{repository:hostile,commit:hostile,runUrl:'javascript:alert(1)'},events:[{time:hostile,level:'error',message:hostile}],deploymentIds:[hostile]};
const responses={
  '/api/releases/':release,
  '/api/releases':[release,{...release,id:'done',status:'SUCCEEDED',mode:'create',source:{runUrl:'https://ci.test/run/1'}}],
  '/api/delivery/metrics':{days:30,since:hostile,teamId:null,overall:summary,environments:{[hostile]:summary,prod:summary},
    weekly:[{weekStart:hostile,deployments:2,failed:1}],recent:[{time:hostile,deploymentId:hostile,application:hostile,environment:hostile,packageId:hostile,first:true,failed:true,failure:hostile,restoredAt:hostile}],
    incidents:{resolved:1,open:0,meanMinutesToResolve:3,medianMinutesToResolve:3},method:hostile},
  '/api/delivery/runtime-residue':{checkedAt:'x',graceSeconds:120,count:2,critical:1,findings:[
    {kind:hostile,severity:'critical',detail:hostile,action:'force-stop',deploymentId:'d"><script>',application:hostile,environment:hostile,dataPlaneId:hostile,state:hostile,workers:[{id:hostile,pid:7}]},
    {kind:'unknown-deployment',severity:'warning',detail:'x',action:'dismiss',deploymentId:'ghost',workers:[]}]},
  '/api/delivery/package-retention':{policy:{keepVersions:5,minAgeDays:14,protectUndeployed:true,pinned:[hostile]},teamId:null,reclaimableBytes:2048,
    candidates:[{teamId:hostile,packageId:hostile,applicationName:hostile,receivedAt:hostile,ageDays:40,bytes:2048}],kept:[{teamId:'technology-team',packageId:hostile,reason:hostile}]},
};

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  for(const tab of ['releases','metrics','residue','retention','integrations']){
    const html=await vm.runInContext(`DLV_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);assert.ok(!html.includes('href="javascript'),tab);
    if(tab!=='integrations')assert.ok(html.includes('&lt;img'),tab);
  }
});

test('release rows link only http(s) CI runs and offer cancel only for open releases',async()=>{
  const c=context(undefined,responses);
  const html=await vm.runInContext('DLV_RENDER.releases()',c);
  assert.ok(html.includes('href="https://ci.test/run/1"'));
  assert.equal((html.match(/data-dlv="release-cancel"/g)||[]).length,1);
  assert.ok(html.includes('data-dlv="release-new"'));
});

test('viewers get no actions; residue actions follow the finding',async()=>{
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  for(const tab of ['releases','residue','retention']){
    const html=await vm.runInContext(`DLV_RENDER.${tab}()`,viewer);
    for(const action of ['release-new','release-cancel','residue-force-stop','residue-dismiss','retention-apply','retention-policy'])assert.ok(!html.includes(`data-dlv="${action}"`),`${tab} ${action}`);
  }
  const owner=context(undefined,responses);
  const residue=await vm.runInContext('DLV_RENDER.residue()',owner);
  assert.ok(residue.includes('data-dlv="residue-force-stop"'));assert.ok(residue.includes('data-dlv="residue-dismiss"'));
  const retention=await vm.runInContext('DLV_RENDER.retention()',owner);
  assert.ok(retention.includes('data-dlv="retention-policy"'));assert.ok(retention.includes('data-dlv="retention-apply"'));
  const manager=context({teamId:'payments',roles:['Application Manager']},responses);
  const managed=await vm.runInContext('DLV_RENDER.retention()',manager);
  assert.ok(!managed.includes('data-dlv="retention-policy"'));assert.ok(managed.includes('data-dlv="retention-apply"'));
});

test('metrics and release filters are sent as query parameters',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("dlv.metrics={days:90,environment:'prod'};dlv.releases={status:'FAILED',environment:'qa'}",c);
  await vm.runInContext('DLV_RENDER.metrics()',c);await vm.runInContext('DLV_RENDER.releases()',c);
  assert.ok(c.requested.includes('/api/delivery/metrics?days=90&environment=prod'));
  assert.ok(c.requested.includes('/api/releases?status=FAILED&environment=qa&limit=300'));
});

test('release details escape values and keep unsafe links as text',async()=>{
  const c=context(undefined,responses);
  vm.runInContext('prodDialog=async(title,body)=>{globalThis.__dialog=esc(title)+body;return null}',c);
  await vm.runInContext("DLV_ACTIONS['release-details']('r')",c);
  const captured=vm.runInContext('globalThis.__dialog',c);
  assert.ok(!captured.includes('<img'));assert.ok(!captured.includes('href="javascript'));assert.ok(captured.includes('&lt;img'));
});

test('helpers: bytes, bands and the console router',()=>{
  const c=context();
  assert.equal(vm.runInContext('dlvBytes(2048)',c),'2 KB');
  assert.equal(vm.runInContext("dlvBand('elite')",c),'<span class="dlv-band elite">elite</span>');
  assert.ok(vm.runInContext("dlvBand('x\" onclick=1')",c).startsWith('<span class="dlv-band ">'));
  assert.equal(c.pageMeta.delivery[1],'Delivery');
  vm.runInContext("state.view='other'",c);
  assert.equal(vm.runInContext('render()',c),'base');
});

test('the view is registered in index.html and visible to delivery teams',()=>{
  const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');
  assert.ok(html.includes('data-view="delivery"'));
  assert.ok(html.indexOf('/delivery.js')>html.indexOf('/production.js'));
  assert.ok(html.includes('/delivery.css'));
  assert.ok(fs.readFileSync(__dirname+'/../web/admin.js','utf8').includes("'apiManagement','delivery']"));
});
