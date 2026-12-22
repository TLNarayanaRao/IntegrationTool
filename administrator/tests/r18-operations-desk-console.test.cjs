const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const web=name=>fs.readFileSync(__dirname+'/../web/'+name,'utf8');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';
const h=hostile,entry={id:'n"><script>',at:h,by:h,text:h,category:h,target:h,followUp:true};
const responses={
  '/api/operations/handover':{generatedAt:h,hours:12,attention:[{deploymentId:h,name:h,status:h,message:h,owner:h,contact:h}],firing:[{id:h,ruleName:h,severity:h,targetName:h,assignee:h}],resolved:1,
    followUps:[entry],notes:[],recoveries:[{at:h,application:h,result:h,detail:h}],changes:[{time:h,actor:h,action:h,targetName:h,outcome:h}],changeCount:1,onCall:[{schedule:h,name:h}]},
  '/api/operations/logbook':[entry,{...entry,doneAt:h,doneBy:h}],
  '/api/operations/unusual':{checkedAt:h,windowMinutes:30,minimumDays:3,notCollecting:[{deploymentId:h,application:h,environment:h}],applications:[
    {deploymentId:'d"><script>',application:h,environment:h,status:'UNUSUAL',historyDays:9,current:{runs:0,averageMs:null},normal:{runs:20,averageMs:5},findings:[{kind:'SILENT',label:h,severity:'critical',detail:h,since:h}],muted:null},
    {deploymentId:'d2',application:h,environment:h,status:'LEARNING',historyDays:1,current:{runs:2,averageMs:3},normal:null,findings:[],muted:{until:h,reason:h}}]},
  '/api/operations/recovery':{policies:[{id:'p"><script>',name:h,environment:h,deploymentId:null,statuses:[h],unhealthySeconds:60,maxAttempts:3,windowMinutes:60,backoffSeconds:30,enabled:true}],
    recovering:[{deploymentId:h,application:h,environment:h,status:h,since:h,attempts:1,maxAttempts:3,gaveUp:false,waiting:h}],events:[{at:h,application:h,environment:h,result:h,detail:h,policyName:h}]},
  '/api/operations/owners':[{application:h,teamId:h,environments:[h],owner:h,contact:h,tier:'1',supportHours:h,description:h,documentationUrl:'https://docs.test/"><script>',missing:[]},
    {application:'b',teamId:'t',environments:[],owner:'',contact:'',tier:'',supportHours:'',description:'',documentationUrl:'javascript:alert(1)',missing:['owner']}],
  '/api/operations/audit-forwarding':{config:{type:'https',url:h,enabled:true,authorizationConfigured:true},status:{error:h,failedAt:h,missedEvents:true}},
};
function context(session={teamId:'technology-team',roles:['Owner']}){
  const state={view:'operationsDesk',session,applications:[],deployments:[{id:'d1',application:hostile,environment:hostile,state:'RUNNING'}],dataPlanes:[],teams:[]};
  const visited=[];
  const c=vm.createContext({state,esc,visited,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,location:{origin:'https://cp.test'},
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:()=>'',setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){return 'base'},confirm:()=>true,
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,clearTimeout,CSS:{escape:x=>x},desk:{query:'old',state:'FAILED'},ops:{environment:'prod',attention:true},chg:{},rops:{},deskNavigate:view=>visited.push(view),
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[{hidden:false,dataset:{view:'reliability'},textContent:'Reliability'},{hidden:true,dataset:{view:'audit'},textContent:'Reliability audit'}],visibilityState:'visible'},
    api:async url=>{const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  for(const name of ['production.js','reliability.js','operations-desk.js'])vm.runInContext(web(name),c);
  return c;
}

test('every tab, form and search result escapes hostile values',async()=>{
  const c=context();
  for(const tab of ['handover','unusual','recovery','owners','forwarding']){
    const html=await vm.runInContext(`OPD_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img')&&!html.includes('<script'),tab);assert.ok(html.includes('&lt;img'),tab);
  }
  const owners=await vm.runInContext('OPD_RENDER.owners()',c);
  assert.ok(!owners.includes('href="javascript'));
  for(const html of [vm.runInContext('opdRecoveryForm',c)(responses['/api/operations/recovery'].policies[0]),vm.runInContext('opdForwardForm',c)({type:'syslog',protocol:'tcp',host:hostile}),
    vm.runInContext('opdResults',c)([{kind:hostile,id:hostile,title:hostile,detail:hostile}],'x')]){assert.ok(!html.includes('<img'));assert.ok(html.includes('&lt;img'))}
});

test('audit forwarding is for the Technology Team and viewers get no change buttons',async()=>{
  const viewer=context({teamId:'orders',teamKind:'delivery',roles:['Application Viewer']});
  assert.ok(!vm.runInContext('opdTabs().map(x=>x[0])',viewer).includes('forwarding'));
  for(const tab of ['handover','unusual','recovery','owners']){
    const html=await vm.runInContext(`OPD_RENDER.${tab}()`,viewer);
    for(const action of ['log-new','log-done','unusual-expected','recovery-new','recovery-edit','owner-edit'])assert.ok(!html.includes(`data-opd="${action}"`),`${tab} ${action}`);
  }
});

test('search opens the right page, clears old filters and offers only visible pages',()=>{
  const c=context();
  vm.runInContext("opdOpen('deployment','d1','Orders')",c);
  assert.deepEqual({...c.desk},{query:'Orders',state:'ALL',plane:'ALL',section:'deployments'});assert.equal(c.ops.attention,false);
  vm.runInContext("opdOpen('incident','i1','x');opdOpen('runbook','r','x');opdOpen('machine','m','x')",c);
  assert.deepEqual([...c.visited],['applications','reliability','runtimeOps','dataPlanes']);
  assert.deepEqual([...vm.runInContext("opdPages('reliab').map(x=>x.id)",c)],['reliability']);
});

test('the handover text lists what is open',()=>{
  const text=vm.runInContext('opdHandoverText',context())({hours:12,generatedAt:'now',attention:[{name:'Orders (prod)',status:'UNHEALTHY',message:'exited',owner:'Asha',contact:'#orders'}],firing:[],followUps:[],recoveries:[],resolved:0,changeCount:2,onCall:[]});
  assert.match(text,/Orders \(prod\): UNHEALTHY, exited \(owner Asha, #orders\)/);assert.match(text,/Firing incidents: none/);
});

test('page, header search and shortcut are wired; the new events are opt-in',()=>{
  const html=web('index.html');
  for(const part of ['data-view="operationsDesk"','/operations-desk.css','/operations-desk.js','id="openSearch"'])assert.ok(html.includes(part),part);
  assert.ok(html.indexOf('/operations-desk.js')>html.indexOf('/reliability.js'));
  assert.ok(web('admin.js').includes("'operationsDesk'"));assert.ok(web('operations-workspace.js').includes('opdSearch()'));
  const c=context();
  assert.ok(vm.runInContext("['recovery','anomaly'].every(k=>PROD_EVENT_KINDS.some(x=>x[0]===k)&&!PROD_DEFAULT_EVENTS.includes(k))",c));
});
