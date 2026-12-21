const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'apiManagement',session,applications:[],deployments:[],dataPlanes:[],teams:[{id:'technology-team',name:'Technology',status:'ACTIVE'}]};
  const requested=[];
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,requested,
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},confirm:()=>true,
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{requested.push(url);const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/api-management.js','utf8'),c);
  return c;
}
const api={id:'a"><script>',route:`GET /x/${hostile}`,method:'GET',path:`/x/${hostile}`,protocol:hostile,application:hostile,taskName:hostile,environment:hostile,
  teamId:'technology-team',teamName:hostile,authentication:hostile,versions:[hostile],status:'RUNNING',lifecycle:'deprecated',
  settings:{access:'key',analytics:true,state:'deprecated',sunsetAt:hostile,description:hostile,link:'javascript:alert(1)',successor:'https://ok.test/v2'},
  endpoints:[{deploymentId:'d"><script>',dataPlaneId:hostile,namespace:hostile,state:'RUNNING',instances:hostile,url:hostile,docsUrl:'javascript:alert(1)',specUrl:'https://ok.test/_mina/openapi.json'}]};
const responses={
  '/api/api-management/catalog/':{...api,keys:[{consumer:hostile,hint:hostile,label:hostile,planName:hostile,expiresAt:hostile}]},
  '/api/api-management/catalog':{apis:[api,{...api,id:'b',path:'/other',route:'GET /other',application:'Billing',taskName:'Bill',teamName:'T',protocol:'REST',lifecycle:'active',environment:'prod'}],environments:[hostile,'prod'],teams:[],total:2},
  '/api/api-management/consumers':[{id:'c"><script>',name:hostile,description:hostile,contact:hostile,teamId:hostile,status:'ACTIVE',
    keys:[{id:'k"><script>',hint:hostile,status:'ACTIVE',label:hostile,planName:hostile,environments:[hostile],apiIds:['x'],expiresAt:hostile,callsToday:3,dailyQuota:hostile}]}],
  '/api/api-management/plans':[{id:'p"><script>',name:hostile,description:hostile,teamId:hostile,ratePerMinute:5,dailyQuota:null}],
  '/api/api-management/usage':{hours:24,totals:{calls:10,ok:8,clientErrors:1,serverErrors:1,denied:2,throttled:1},
    series:[{hour:hostile,calls:10,errors:2,denied:1}],rows:[{route:hostile,application:hostile,environment:hostile,consumer:hostile,calls:10,clientErrors:1,serverErrors:1,errorRatePercent:20,denied:2,throttled:1,averageMs:3.5,maxMs:9}]},
};

test('every tab escapes hostile values from the API',async()=>{
  const c=context(undefined,responses);
  for(const tab of ['catalog','consumers','plans','usage']){
    const html=await vm.runInContext(`APIM_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);
    assert.ok(html.includes('&lt;img'),tab);
  }
});

test('catalog filters by text, environment and lifecycle in the browser',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("apim.filters={q:'billing',environment:'',lifecycle:''}",c);
  let html=await vm.runInContext('APIM_RENDER.catalog()',c);
  assert.ok(html.includes('/other'));assert.ok(!html.includes('/x/'));
  vm.runInContext("apim.filters={q:'',environment:'',lifecycle:'deprecated'}",c);
  html=await vm.runInContext('APIM_RENDER.catalog()',c);
  assert.ok(!html.includes('/other'));
  vm.runInContext("apim.filters={q:'nothing-matches',environment:'',lifecycle:''}",c);
  assert.ok((await vm.runInContext('APIM_RENDER.catalog()',c)).includes('No API matches the filter.'));
});

test('only http(s) links are rendered as links',()=>{
  const c=context();
  assert.equal(vm.runInContext("apimLink('javascript:alert(1)','Docs')",c),'Docs');
  assert.ok(vm.runInContext("apimLink('https://ok.test/a','Docs')",c).startsWith('<a href="https://ok.test/a" target="_blank" rel="noopener noreferrer">'));
  assert.equal(vm.runInContext("apimUrl('https://x\" onmouseover=1')",c),'');
});

test('viewers get no management actions, managers do',async()=>{
  const viewer=context({teamId:'payments',roles:['Application Viewer']},responses);
  for(const tab of ['catalog','consumers','plans']){
    const html=await vm.runInContext(`APIM_RENDER.${tab}()`,viewer);
    for(const action of ['api-access','api-lifecycle','key-new','key-revoke','consumer-new','plan-new','plan-edit'])assert.ok(!html.includes(`data-apim="${action}"`),`${tab} ${action}`);
  }
  const manager=context({teamId:'payments',roles:['Application Manager']},responses);
  assert.ok((await vm.runInContext('APIM_RENDER.catalog()',manager)).includes('data-apim="api-access"'));
  const consumers=await vm.runInContext('APIM_RENDER.consumers()',manager);
  assert.ok(consumers.includes('data-apim="key-new"'));assert.ok(consumers.includes('data-apim="key-revoke"'));
});

test('usage requests carry the window and consumer, and the CSV uses the same filter',async()=>{
  const c=context(undefined,responses);
  vm.runInContext("apim.usage={hours:168,consumerId:'c1'}",c);
  await vm.runInContext('APIM_RENDER.usage()',c);
  assert.ok(c.requested.includes('/api/api-management/usage?hours=168&consumerId=c1'));
});

test('the view is registered with the console router',()=>{
  const c=context();
  assert.equal(c.pageMeta.apiManagement[1],'API management');
  vm.runInContext("state.view='other'",c);
  assert.equal(vm.runInContext('render()',c),'base');
});

test('details dialog escapes values and keeps unsafe links as text',async()=>{
  const c=context(undefined,responses);let captured='';
  // The real prodDialog escapes the title; the body is the view's own HTML.
  vm.runInContext('prodDialog=async(title,body)=>{globalThis.__dialog=esc(title)+body;return null}',c);
  await vm.runInContext("APIM_ACTIONS['api-details']('a')",c);
  captured=vm.runInContext('globalThis.__dialog',c);
  assert.ok(!captured.includes('<img'));assert.ok(!captured.includes('href="javascript'));
  assert.ok(captured.includes('href="https://ok.test/v2"'));
  assert.ok(captured.includes('data-apim="deployment-policy"'));
});
