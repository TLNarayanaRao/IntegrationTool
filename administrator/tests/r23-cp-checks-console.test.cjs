const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

// The form handlers of admin.js with a page made of plain objects.
function forms(api){
  const source=web('admin.js').replace(/\r\n/g,'\n'),nodes={},toasts=[];let loads=0;
  const q=key=>nodes[key]??={value:'',dataset:{},disabled:false,close(){this.closed=true},reset(){this.wasReset=true},querySelector(){return this.button??={disabled:false}}};
  const start=source.indexOf('function submitOnce('),end=source.indexOf("q('#teamForm').onsubmit"),last=source.match(/^q\('#principalForm'\)\.onsubmit=.*$/m)[0];
  assert.ok(start>0&&end>start);
  vm.runInContext(source.slice(start,end)+last,vm.createContext({q,api,JSON,toast:(text,bad)=>toasts.push([text,Boolean(bad)]),load:async()=>{loads++}}));
  return {q,toasts,loads:()=>loads};
}
const submit=(form,button)=>form.onsubmit({preventDefault(){},currentTarget:form,submitter:button});

test('a double click sends a form once',async()=>{
  for(const id of ['dataPlaneForm','capabilityForm','resourceForm','principalForm']){
    let calls=0,finish;const page=forms(()=>{calls++;return new Promise(resolve=>finish=resolve)});
    const form=page.q('#'+id),button={disabled:false};
    const first=submit(form,button),second=submit(form,button);
    assert.equal(calls,1,id);assert.equal(button.disabled,true,id);
    finish({});await Promise.all([first,second]);
    assert.equal(button.disabled,false,id);assert.equal(page.loads(),1,id);assert.equal(page.toasts.length,1,id);
  }
});
test('a refused form can be corrected and sent again',async()=>{
  let calls=0;const page=forms(async()=>{if(++calls===1)throw Error('Name is taken')});
  const form=page.q('#principalForm'),button={disabled:false};
  await submit(form,button);
  assert.deepEqual(page.toasts,[['Name is taken',true]]);assert.equal(button.disabled,false);assert.ok(!page.q('#principalDialog').closed);
  await submit(form,button);
  assert.equal(calls,2);assert.ok(page.q('#principalDialog').closed);
});

function production(responses,session={teamId:'technology-team',roles:['Owner']}){
  const c=vm.createContext({state:{view:'production',session,deployments:[],dataPlanes:[]},esc,fmt:x=>String(x??''),status:x=>esc(x),panel:(t,s,b,a='')=>a+b,
    metric:()=>'',setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){},controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},
    document:{addEventListener(){},querySelector:()=>null,visibilityState:'visible'},api:async url=>responses[url.split('?')[0]]});
  vm.runInContext(web('production.js'),c);
  vm.runInContext('var seen;prodDialog=async(title,body)=>{seen=body;return null}',c);
  return c;
}
const hostile='"><img src=x onerror=alert(1)>';
test('SLOs and maintenance windows have an edit form with their current values',async()=>{
  const c=production({'/api/production/slos':[{id:'s',name:hostile,application:hostile,objectivePercent:99.9,latencyThresholdMs:250.5,windowDays:7,taskId:hostile,status:'MET',windows:[],errorBudget:null}],
    '/api/production/maintenance-windows':[{id:'w',name:hostile,comment:hostile,status:'ACTIVE',startsAt:'2027-01-01T10:00:00+00:00',endsAt:'2027-01-01T12:00:00+00:00',suppressAlerts:true,freezeChanges:false},
      {id:'old',name:'old',status:'EXPIRED',startsAt:'2026-01-01T10:00:00+00:00',endsAt:'2026-01-01T12:00:00+00:00'}]});
  assert.match(await vm.runInContext('PROD_RENDER.slos()',c),/data-prod="slo-edit"/);
  await vm.runInContext("PROD_ACTIONS['slo-edit']('s')",c);
  assert.ok(!c.seen.includes('<img')&&c.seen.includes('value="99.9"')&&c.seen.includes('value="250.5"')&&!c.seen.includes('name="deploymentId"'));
  const html=await vm.runInContext('PROD_RENDER.maintenance()',c);
  assert.equal(html.split('data-prod="window-edit"').length,2);
  await vm.runInContext("PROD_ACTIONS['window-edit']('w')",c);
  assert.ok(!c.seen.includes('<img'));assert.match(c.seen,/name="startsAt"[^>]*disabled/);assert.doesNotMatch(c.seen,/name="endsAt"[^>]*disabled/);
});
test('viewers and delivery teams are not offered changes they may not make',async()=>{
  const c=production({'/api/production/slos':[{id:'s',name:'x',status:'MET',windows:[]}],'/api/production/maintenance-windows':[{id:'w',name:'x',status:'ACTIVE'}]},{teamId:'payments',roles:['Application Viewer']});
  assert.doesNotMatch(await vm.runInContext('PROD_RENDER.slos()',c),/slo-edit/);
  assert.doesNotMatch(await vm.runInContext('PROD_RENDER.maintenance()',c),/window-edit/);
});

test('capacity says when its charts show only part of the jobs',async()=>{
  for(const [cut,shown] of [[true,true],[false,false],[undefined,false]]){
    const c=production({'/api/runtime-ops/capacity':{planes:[],deployments:[],hostMetrics:true,trendTruncated:cut}});
    vm.runInContext(web('runtime-ops.js'),c);
    assert.equal(/more jobs than one chart can load/.test(await vm.runInContext('ROPS_RENDER.capacity()',c)),shown,String(cut));
  }
});
