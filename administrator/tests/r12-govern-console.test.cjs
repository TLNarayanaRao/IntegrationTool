const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'governance',session,applications:[{environments:['dev','production']}],deployments:[],dataPlanes:[],teams:[{id:'technology-team',name:'Technology',status:'ACTIVE'}]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{requested.push(url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/governance.js','utf8'),c);
  return c;
}
const responses={
  '/api/governance/posture':{checkedAt:'t',summary:{critical:1,warning:0,ok:0},checks:[{id:'x',title:hostile,status:'critical',detail:hostile,remediation:hostile}]},
  '/api/governance/service-accounts':[{id:'a"><script>',name:hostile,description:hostile,teamId:hostile,scopes:[hostile],environmentScopes:{[hostile]:[hostile]},
    allowedNetworks:[hostile],status:'ACTIVE',tokenHint:hostile,expiresAt:'x',lastUsedFrom:hostile}],
  '/api/governance/credentials':{credentials:[{credentialId:'c"><script>',kind:hostile,name:hostile,teamId:hostile,status:'ACTIVE',roles:[hostile],lastSeenAt:'x',
    lastAddress:hostile,addresses:[hostile,'b'],requests:hostile,denied:1,stale:true,idleDays:0,revocable:true}],
    lockouts:[{address:hostile,locked:true,failedCredentials:3,limit:3,retryAfterSeconds:hostile,lastFailureSecondsAgo:1}],throttle:{limit:3,windowSeconds:300},settings:{unusedCredentialDays:90}},
  '/api/governance/secrets':{policy:{secretRotationDays:180,secretVersionsKept:10},secrets:[{key:hostile,environments:[hostile],deploymentCount:1,distinctValues:2,missing:1,rotationDue:1,
    deployments:[{deploymentId:'d',application:hostile,environment:hostile,dataPlaneId:hostile,teamId:'t',state:'RUNNING',configured:true,version:2,versions:2,fingerprint:hostile,ageDays:3,lastChangedBy:hostile}]}]},
  '/api/governance/quotas':[{teamId:'t"><script>',name:hostile,kind:hostile,limits:{maxDeployments:2,maxInstances:hostile},usage:{deployments:1,instances:'1;background:url(x)',packages:0}}],
  '/api/governance/settings':{serviceAccountDefaultDays:90,serviceAccountMaxDays:365,unusedCredentialDays:90,secretRotationDays:0,secretVersionsKept:10},
};

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  for(const tab of ['posture','accounts','credentials','secrets','quotas','configuration']){
    const html=await vm.runInContext(`GOV_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);assert.ok(!html.includes('url(x)'),tab);
    if(!['configuration'].includes(tab))assert.ok(html.includes('&lt;img'),tab);
  }
});

test('delivery teams see secrets and quotas only, managers can rotate',async()=>{
  const manager=context({teamId:'payments',roles:['Application Manager']},responses);
  assert.equal(vm.runInContext('govTabs().map(([id])=>id).join()',manager),'secrets,quotas');
  const managed=await vm.runInContext('GOV_RENDER.secrets()',manager);
  assert.ok(managed.includes('data-gov="secret-rotate"'));
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  assert.ok(!(await vm.runInContext('GOV_RENDER.secrets()',viewer)).includes('data-gov="secret-rotate"'));
  assert.ok(!(await vm.runInContext('GOV_RENDER.quotas()',manager)).includes('data-gov="quota-edit"'));
  const tech=context(undefined,responses);
  assert.equal(vm.runInContext('govTabs().length',tech),6);
});

test('environment scopes parse from and format to one line per environment',()=>{
  const c=context();
  const parsed=vm.runInContext('govParseEnvironmentScopes("test: deploy, operate\\n\\nproduction:")',c);
  assert.deepEqual(JSON.parse(JSON.stringify(parsed)),{test:['deploy','operate'],production:[]});
  assert.throws(()=>vm.runInContext('govParseEnvironmentScopes("no colon")',c),/environment: scope/);
  assert.equal(vm.runInContext('govFormatEnvironmentScopes({test:["deploy"],production:[]})',c),'test: deploy\nproduction: ');
});

test('the console links the governance view after production.js',()=>{
  const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');
  assert.ok(html.includes('data-view="governance"'));
  assert.ok(html.indexOf('/production.js')<html.indexOf('/governance.js'));
  assert.ok(html.includes('/governance.css'));
  const c=context();
  vm.runInContext("state.view='home'",c);
  assert.equal(vm.runInContext('render()',c),'base');
  assert.ok(vm.runInContext('pageMeta.governance[1]',c).includes('Security'));
});
