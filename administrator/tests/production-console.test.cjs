const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function context(session={teamId:'technology-team',roles:['Owner']},responses={}){
  const state={view:'production',session,applications:[],deployments:[],dataPlanes:[],teams:[]};
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l)=>`<b>${esc(v)}</b>${esc(l)}`,
    setStats(){},noAction(){},toast(){},teamName:x=>x,planeName:x=>x,q:()=>null,pageMeta:{},render(){return 'base'},
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,visibilityState:'visible'},
    api:async url=>{const key=Object.keys(responses).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);return c;
}
test('delivery teams see only team-scoped production tabs',()=>{
  const tech=context();assert.ok(vm.runInContext("prodTabs().map(x=>x[0])",tech).includes('ledger'));
  const delivery=context({teamId:'payments',roles:['Application Manager']});
  const tabs=vm.runInContext("prodTabs().map(x=>x[0]).join()",delivery);
  assert.equal(tabs,'overview,rollouts,promotions,maintenance,slos,tracking,drift');
  assert.equal(vm.runInContext('prodCanManage()',delivery),true);
  assert.equal(vm.runInContext('prodCanManage()',context({teamId:'payments',roles:['Application Viewer']})),false);
});
test('query strings skip blanks and encode values',()=>{
  const c=context();
  assert.equal(vm.runInContext("prodQuery({a:'',b:null,c:'x y',d:'1&2'})",c),'?c=x+y&d=1%262');
  assert.equal(vm.runInContext("prodQuery({})",c),'');
});
test('rollout and incident rows escape hostile values',async()=>{
  const hostile='<img src=x onerror=alert(1)>';
  const c=context(undefined,{'/api/production/rollouts':[{id:'"><script>',name:hostile,applicationName:hostile,targetPackageId:hostile,status:'WAITING_APPROVAL',currentWave:0,waves:[{}],deployments:{a:{}},createdBy:{name:hostile}}],
    '/api/production/alert-rules':[{id:'r',name:hostile,metric:'error-rate',operator:'>=',threshold:5,severity:'warning',channelIds:[],firing:0,pending:0}],
    '/api/production/alert-incidents':[{id:'i',ruleName:hostile,targetName:hostile,status:'FIRING',severity:'critical',lastValue:9,operator:'>=',threshold:5}],
    '/api/production/alert-metrics':[{metric:'error-rate'}],'/api/production/notification-channels':[]});
  for(const tab of ['rollouts','alerts']){
    const html=await vm.runInContext(`PROD_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img'),tab);assert.ok(!html.includes('"><script>'),tab);
    assert.ok(html.includes('&lt;img'),tab);
  }
  const html=await vm.runInContext('PROD_RENDER.rollouts()',c);
  assert.ok(html.includes('data-prod="rollout-promote"'));
});
test('the production view wraps the previous renderer',()=>{
  const c=context();c.state.view='applications';
  assert.equal(vm.runInContext('render()',c),'base');
  assert.ok(vm.runInContext('pageMeta.production[1]',c).includes('Production'));
});
