// Final Control Plane review (19 December 2026): runtime operations console regressions.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function context(responses){
  const state={view:'runtimeOps',session:{teamId:'technology-team',roles:['Owner']},applications:[],deployments:[],dataPlanes:[],teams:[]};
  const c=vm.createContext({state,esc,fmt:x=>x?`[${x}]`:'—',status:x=>`<span>${esc(x)}</span>`,
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l,d='')=>`<b>${esc(v)}</b>${esc(l)}${esc(d)}`,
    setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,
    CSS:{escape:x=>x},document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/runtime-ops.js','utf8'),c);
  return c;
}

test('finished commands show when they finished (the API field is completedAt)',async()=>{
  const c=context({'/api/runtime-ops/commands':[{id:'c',spec:{taskId:'t'},status:'SUCCEEDED',dataPlaneId:'p',createdAt:'2026-12-19T10:00:00Z',
    completedAt:'2026-12-19T10:00:05Z',expiresAt:'2026-12-19T10:15:00Z',result:{message:'Job completed'}}]});
  const html=await vm.runInContext('ROPS_RENDER.commands()',c);
  assert.ok(html.includes('finished [2026-12-19T10:00:05Z]'),html);
  assert.ok(!html.includes('expires'),html);
});

test('runbooks name their deployment on the first render (not its id)',async()=>{
  const c=context({'/api/runtime-ops/runbooks':[{id:'r',name:'Shed load',steps:[],deploymentId:'d1',actions:[],ruleIds:[],enabled:true}],
    '/api/runtime-ops/runbook-runs':[],'/api/runtime-ops/intake':[{deploymentId:'d1',application:'Orders',environment:'prod',state:'RUNNING',starters:[],history:[]}]});
  vm.runInContext('rops.cache.deployments=null',c);  // renderRuntimeOps() clears the cache before every render
  const html=await vm.runInContext('ROPS_RENDER.runbooks()',c);
  assert.ok(html.includes('Orders · prod'),html);
  assert.ok(!html.includes('d1 ·'),html);
});

test('a failed job lists who replayed it and when (requestedBy / requestedAt)',async()=>{
  const c=context({'/api/runtime-ops/failed-jobs/':{id:'j',taskId:'t',status:'REPLAYED',kind:'message',inputEncoding:'json',input:{a:1},
    replays:[{commandId:'c',requestedAt:'2026-12-19T10:00:00Z',requestedBy:'Ops <b>Lead</b>',reason:'partner back',status:'SUCCEEDED',editedInput:false}]}});
  let body='';c.prodDialog=async(_title,html)=>{body=html};
  await vm.runInContext("ROPS_ACTIONS_HANDLERS['job-view']('d/j')",c);
  assert.ok(body.includes('Ops &lt;b&gt;Lead&lt;/b&gt;'),body);
  assert.ok(body.includes('[2026-12-19T10:00:00Z]'),body);
});
