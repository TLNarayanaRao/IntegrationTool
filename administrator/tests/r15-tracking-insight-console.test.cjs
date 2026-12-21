// Insight hub execution explorer: business-key (tracked field) search and display.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
function context(responses){
  const state={view:'insight',session:{teamId:'technology-team',roles:['Owner']},applications:[],deployments:[{id:'d1',application:'orders',environment:'prod',state:'RUNNING'}],dataPlanes:[],teams:[]};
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
const responses={'/api/insight/executions':{total:2,offset:0,limit:50,truncated:false,visibleDeployments:1,trackedDeployments:1,items:[
  {source:'timing',deploymentId:'d1',correlationId:'c1',taskId:'orders',application:'orders',status:'SUCCEEDED',activityCount:2,
   trackedFields:[{name:'orderNumber',value:hostile,taskId:'orders'},{name:'card',value:'…1111',masked:true},{name:'note',value:'x'.repeat(10),truncated:true}]},
  {source:'failed-job',deploymentId:'d1',correlationId:'c2',taskId:'orders',application:'orders',status:'FAILED',activityCount:0}]}};

test('business key filters are sent as query strings and shown in the form',async()=>{
  const c=context(responses);
  vm.runInContext("Object.assign(ih.exec,{key:'orderNumber',value:'SO-1*',status:'failed'})",c);
  const html=await vm.runInContext('IH_RENDER.executions()',c);
  assert.ok(c.requested.includes('/api/insight/executions?key=orderNumber&value=SO-1*&status=failed&offset=0&limit=50'),c.requested.join('\n'));
  assert.ok(html.includes('name="key"')&&html.includes('name="value"'));
  assert.ok(html.includes('value="orderNumber"')&&html.includes('value="SO-1*"'));
  assert.ok(html.includes('business key'));
});

test('tracked fields render escaped; unmasked values search, masked ones do not',async()=>{
  const html=await vm.runInContext('IH_RENDER.executions()',context(responses));
  assert.ok(!html.includes('<img'));assert.ok(html.includes('&lt;img'));
  assert.ok(html.includes('data-ih="exec-key" data-key="orderNumber"'));
  assert.ok(html.includes('class="ih-key masked"'));
  assert.ok(!/data-ih="exec-key" data-key="card"/.test(html),'masked values are never offered as a search');
  assert.ok(html.includes('note = xxxxxxxxxx…'),'truncated values are marked');
  assert.equal((html.match(/ih-keys/g)||[]).length,1,'rows without tracked fields render no chip list');
});

test('a chip starts a business key search on the explorer',async()=>{
  const c=context(responses);
  vm.runInContext("ih.tab='logs';Object.assign(ih.exec,{correlationId:'old',offset:50})",c);
  c.state.view='other';
  await vm.runInContext("IH_HANDLERS['exec-key']('',{dataset:{key:'orderNumber',value:'SO-1001'}})",c);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify([ih.tab,ih.exec.key,ih.exec.value,ih.exec.correlationId,ih.exec.offset])',c)),
    ['executions','orderNumber','SO-1001','',0]);
  assert.ok(c.requested.some(url=>url.startsWith('/api/insight/executions?key=orderNumber&value=SO-1001')),c.requested.join('\n'));
});

test('the chip list is bounded',()=>{
  const c=context(responses);
  const fields=Array.from({length:7},(_,i)=>({name:`f${i}`,value:String(i)}));
  c.fields=fields;
  const html=vm.runInContext('ihKeys(fields,4)',c);
  assert.equal((html.match(/class="ih-key"/g)||[]).length,4);assert.ok(html.includes('+3 more'));
  assert.equal(vm.runInContext('ihKeys([])',c),'');assert.equal(vm.runInContext('ihKeys(undefined)',c),'');
  assert.ok(fs.readFileSync(__dirname+'/../web/insight-hub.css','utf8').includes('.ih-key.masked'));
});
