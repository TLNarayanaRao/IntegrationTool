const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8').replace(/\r\n/g,'\n');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='"><img src=x onerror=alert(1)>';
const line=(source,start)=>{const found=source.split('\n').find(value=>value.startsWith(start));assert.ok(found,start);return found};

// ------------------------------------------------------------------ admin.js
function admin(api){
  const source=web('admin.js'),nodes={},toasts=[];
  const node=key=>nodes[key]??={textContent:'',innerHTML:'',value:'',showModal(){this.open=true},querySelector:()=>null,prepend(){},appendChild(){},set disabled(x){}};
  const c=vm.createContext({state:{view:'operations',applications:[],deployments:[]},esc,api,q:node,JSON,toast:(text,bad)=>toasts.push([text,Boolean(bad)]),load:async()=>{},confirm:()=>true,
    jsArg:x=>esc(JSON.stringify(x)),status:x=>esc(x),fmt:x=>String(x??''),planeName:x=>x,revisionHtml:()=>'',panel:(t,s,b)=>`${t}${b}`,metric:()=>'',setStats(){},noAction(){},
    document:{createElement:()=>({style:{},set innerHTML(x){this.html=x},isConnected:true})},ensureLogsDialog:()=>node('dialog')});
  return {c,node,toasts,run:(...starts)=>{for(const start of starts)vm.runInContext(line(source,start),c)},source};
}
const deferred=()=>{const waiting={};return {waiting,api:url=>new Promise((resolve,reject)=>{(waiting[url]??=[]).push({resolve,reject})})}};
const settle=()=>new Promise(resolve=>setImmediate(resolve));

test('a slow answer for another application does not replace the logs on screen',async()=>{
  const {waiting,api}=deferred(),page=admin(api);page.run('async function viewLogs');
  const a=page.c.viewLogs('a'),b=page.c.viewLogs('b');
  const answer=(id,text)=>{waiting[`/api/deployments/${id}`][0].resolve({application:text,packageId:'p',environment:'dev'});waiting[`/api/deployments/${id}/logs?lines=2000`][0].resolve([{instanceId:'i',lines:[text]}])};
  answer('b','second');await b;answer('a','first');await a;
  assert.match(page.node('#applicationLogsSubtitle').textContent,/second/);
  assert.match(page.node('#applicationLogsContent').innerHTML,/second/);
  const c1=page.c.viewLogs('c');
  assert.equal(page.node('#applicationLogsSubtitle').textContent,'','the name of the application before is gone while loading');
  waiting['/api/deployments/c'][0].reject(Error('gone'));waiting['/api/deployments/c/logs?lines=2000'][0].resolve([]);await c1;
  assert.match(page.node('#applicationLogsContent').innerHTML,/gone/);
});
test('a slow answer for another application does not replace the details on screen',async()=>{
  const {waiting,api}=deferred(),page=admin(api);page.run('async function details');
  const a=page.c.details('a'),b=page.c.details('b');
  const answer=async(id,name)=>{waiting[`/api/deployments/${id}`][0].resolve({id,application:name,packageId:'p',environment:'dev',desiredInstances:1});await settle();waiting[`/api/deployments/${id}/logs`][0].resolve([]);await settle();waiting[`/api/revisions/deployment/${id}`][0].resolve([])};
  await answer('b','second');await b;await answer('a','first');await a;
  assert.equal(page.node('#detailsTitle').textContent,'second');
});
test('the operations page does not write over the page opened meanwhile',async()=>{
  for(const fails of [false,true]){
    const {waiting,api}=deferred(),page=admin(api);page.run('async function renderOperations');
    const done=page.c.renderOperations();
    page.c.state.view='teams';page.node('#content').innerHTML='TEAMS';
    for(const [url,[wait]] of Object.entries(waiting))fails?wait.reject(Error('no')):wait.resolve(/tree/.test(url)?{dataPlanes:[]}:/metrics/.test(url)?{}:[]);
    await done;
    assert.equal(page.node('#content').innerHTML,'TEAMS');
  }
});
test('a second click on an application action waits for the first one',async()=>{
  const {waiting,api}=deferred(),page=admin(api);
  page.run('async function lifecycle','async function saveDeploymentConfig','async function deployExisting','async function revertDeployment','async function instanceControl','const runningActions','function onceAtATime','lifecycle=onceAtATime');
  page.c.details=async()=>{};
  const first=page.c.lifecycle('a','stop'),second=page.c.lifecycle('a','stop'),other=page.c.lifecycle('b','stop');
  assert.equal(waiting['/api/deployments/a/stop'].length,1);assert.equal(waiting['/api/deployments/b/stop'].length,1);
  assert.match(page.toasts[0][0],/still running/);
  waiting['/api/deployments/a/stop'][0].reject(Error('refused'));waiting['/api/deployments/b/stop'][0].resolve({});
  await Promise.all([first,second,other]);
  const again=page.c.lifecycle('a','stop');assert.equal(waiting['/api/deployments/a/stop'].length,2,'free again after a refusal');
  waiting['/api/deployments/a/stop'][1].resolve({});await again;
  page.c.saveDeploymentConfig('a',true);page.c.saveDeploymentConfig('a',true);
  assert.equal(waiting['/api/deployments/a/configuration'].length,1);
});

// ------------------------------------------------------------------ labels on the application cards
function workspace(session={teamId:'technology-team',roles:[]}){
  const c=vm.createContext({state:{session,applications:[],deployments:[],teams:[]},desk:{section:'deployments'},deskFilter:x=>x,localStorage:{getItem:()=>null,setItem(){}},
    esc,teamName:x=>x,planeName:x=>x,status:x=>esc(x)});
  vm.runInContext(web('operations-workspace.js'),c);return c;
}
test('applications are filtered by label and a label that is gone stops filtering',()=>{
  const c=workspace();c.state.deployments=[{id:'a',labels:['nightly']},{id:'b',labels:['nightly','pay']},{id:'c'}];
  vm.runInContext("ops.label='nightly'",c);
  assert.equal(vm.runInContext('opsItems().map(x=>x.id).join()',c),'a,b');
  assert.match(vm.runInContext('opsControls()',c),/<option selected>nightly<\/option>/);
  c.state.deployments=[{id:'c'}];
  assert.ok(!vm.runInContext('opsControls()',c).includes('opsLabel'));
  assert.equal(vm.runInContext('opsItems().length',c),1);
  c.desk.section='packages';c.state.applications=[{id:'p'}];vm.runInContext("ops.label='nightly'",c);
  assert.equal(vm.runInContext('opsItems().length',c),1);
});
test('labels are escaped, exported, and offered for editing only to those who may',()=>{
  const c=workspace();c.item={id:hostile,application:hostile,teamId:'t',state:'RUNNING',labels:[hostile]};c.state.deployments=[c.item];
  const html=vm.runInContext('opsCard(item)+opsControls()',c);
  assert.ok(!html.includes('<img')&&html.includes('data-opd="labels-edit"')&&html.includes('ops-labels'));
  assert.equal(vm.runInContext('opsInventoryRows([item],false)[0].labels',c),hostile);
  const viewer=workspace({teamId:'t',roles:['Application Viewer']});viewer.item={...c.item,labels:[]};
  const plain=vm.runInContext('opsCard(item)',viewer);
  assert.ok(!plain.includes('labels-edit')&&!plain.includes('ops-labels'));
});
test('the search of the application list finds labels',()=>{
  const c=vm.createContext({q:()=>({addEventListener(){}}),teamName:x=>x,planeName:x=>x});
  vm.runInContext(web('control-desk.js'),c);
  c.items=[{id:'a',application:'x',labels:['Month-end']},{id:'b',application:'y'}];
  assert.equal(vm.runInContext("desk.query='month-end';deskFilter(items).map(x=>x.id).join()",c),'a');
});

// ------------------------------------------------------------------ operations desk tabs
function operations(answers,session={teamId:'technology-team',roles:['Owner']}){
  const urls=[],listeners=[];
  const c=vm.createContext({state:{view:'operationsDesk',session,deployments:[{id:'d',application:'Orders',environment:'dev',labels:['pay']}],teams:[{id:'t',name:hostile}],dataPlanes:[]},esc,urls,fmt:x=>String(x??''),status:x=>esc(x),location:{origin:'https://cp.test'},
    planeName:x=>x,panel:(t,s,b,a='')=>`<h2>${esc(t)}</h2>${a}${b}`,metric:(v,l)=>`${l}=${v}`,setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){},load:async()=>{urls.push('LOAD')},confirm:()=>true,controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,clearTimeout,
    document:{addEventListener:(type,run)=>listeners.push([type,run]),querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async(url,options)=>{urls.push(options?.method?`${options.method} ${url} ${options.body}`:url);const answer=answers[url.split('?')[0]];return typeof answer==='function'?answer(url):answer}});
  for(const name of ['production.js','reliability.js','operations-desk.js','operations-knowledge.js','fleet-lookup.js','coming-up.js','fleet-activity.js'])vm.runInContext(web(name),c);
  c.submit=form=>{for(const [type,run] of listeners)if(type==='submit')run({preventDefault(){},target:form})};
  return c;
}
const event=(extra={})=>({id:'e',time:'2026-01-01T00:00:00Z',actor:hostile,teamId:'t',action:hostile,target:hostile,targetName:hostile,outcome:'failure',detail:{a:hostile},...extra});
const events=(items,total=items.length,offset=0)=>({'/api/operations/activity':{items,total,offset,limit:100}});

test('activity escapes every value and shows failures',async()=>{
  const html=await vm.runInContext('OPD_RENDER.activity()',operations(events([event(),event({outcome:'success',targetName:null,detail:null})])));
  assert.ok(!html.includes('<img')&&html.includes('failure')&&!html.includes('null')&&!html.includes('ops-pagination'));
});
test('activity has pages with disabled ends and returns to the first page when the list became shorter',async()=>{
  const first=await vm.runInContext('OPD_RENDER.activity()',operations(events([event()],250)));
  assert.match(first,/data-id="-1" disabled/);assert.doesNotMatch(first,/data-id="1" disabled/);assert.match(first,/1 to 1 of 250/);
  const c=operations({'/api/operations/activity':url=>/offset=200/.test(url)?{items:[],total:1,offset:200}:{items:[event()],total:1,offset:0}});
  vm.runInContext('opa.offset=200',c);
  assert.ok((await vm.runInContext('OPD_RENDER.activity()',c)).includes('<tbody>'));
  assert.equal(vm.runInContext('opa.offset',c),0);
});
test('activity filters are sent, start at the first page, and an empty list explains itself',async()=>{
  const c=operations(events([]));
  vm.runInContext('opa.offset=300',c);
  c.submit({closest:()=>null,matches:x=>x==='[data-opa-activity]',elements:Object.fromEntries(Object.entries({action:'deployment.stop',actor:' ada ',target:'a&b',outcome:'failure',since:'2026-01-02T03:04'}).map(([k,v])=>[k,{value:v}]))});
  const html=await vm.runInContext('OPD_RENDER.activity()',c),url=new URL(c.urls.at(-1),'https://cp.test');
  assert.equal(url.searchParams.get('target'),'a&b');assert.equal(url.searchParams.get('actor'),'ada');assert.equal(url.searchParams.get('offset'),'0');
  assert.equal(url.searchParams.get('since'),new Date('2026-01-02T03:04').toISOString());
  assert.match(html,/No recorded activity matches/);
});
test('only the Technology Team chooses a team',async()=>{
  assert.match(await vm.runInContext('OPD_RENDER.activity()',operations(events([]))),/name="teamId"/);
  assert.doesNotMatch(await vm.runInContext('OPD_RENDER.activity()',operations(events([]),{teamId:'t',teamKind:'delivery',roles:['Application Manager']})),/name="teamId"/);
});
const unused=(items,extra={})=>({'/api/operations/unused':{days:30,jobDays:30,items,total:items.length,notMeasured:0,...extra}});
test('unused applications are escaped and the limits of the answer are explained',async()=>{
  const row={deploymentId:hostile,application:hostile,environment:hostile,teamId:'t',dataPlaneId:hostile,packageId:hostile,reason:hostile,detail:hostile,since:'x',idleDays:40,owner:hostile};
  const html=await vm.runInContext('OPD_RENDER.unused()',operations(unused([row,{...row,reason:'no-jobs',owner:''}],{days:90,total:5,notMeasured:3})));
  assert.ok(!html.includes('<img'));
  for(const text of ['No owner recorded','Jobs are kept for 30 days','3 running application(s)','first 2 of 5','40 days'])assert.ok(html.includes(text),text);
  assert.match(await vm.runInContext('OPD_RENDER.unused()',operations(unused([]))),/Nothing was unused/);
});
test('labels are edited in a dialog and the list is loaded again',async()=>{
  const c=operations({'/api/operations/labels/d':{labels:['a']}});
  vm.runInContext("var seen;prodDialog=async(title,body,options)=>{seen=title+body;return options.onSubmit({elements:{labels:{value:' a, ,b c '}}})}",c);
  await vm.runInContext("OPD_ACTIONS['labels-edit']('d')",c);
  assert.match(c.seen,/value="pay"/);
  assert.deepEqual(c.urls.filter(x=>x==='LOAD'||x.startsWith('PUT')),['PUT /api/operations/labels/d {"labels":["a","b c"]}','LOAD']);
});
test('opening an application clears every filter that could hide it',()=>{
  const c=operations({});
  vm.runInContext("var desk={},ops={environment:'x',team:'x',health:'x',label:'x',attention:true,favorites:true},went='';deskNavigate=view=>{went=view}",c);
  vm.runInContext("OPD_ACTIONS['unused-open']('d')",c);
  assert.equal(JSON.stringify(c.ops),JSON.stringify({environment:'',team:'',health:'',label:'',attention:false,favorites:false}));
  assert.equal(c.went,'applications');assert.equal(c.desk.selected,'d');
});
test('the tabs are unique and their file loads before the page links',()=>{
  const tabs=vm.runInContext('OPD_TABS.map(x=>x[0])',operations({}));
  assert.equal(new Set(tabs).size,tabs.length);assert.ok(tabs.includes('activity')&&tabs.includes('unused'));
  const html=web('index.html');
  assert.ok(html.indexOf('/fleet-activity.js')>html.indexOf('/coming-up.js')&&html.indexOf('/fleet-activity.js')<html.indexOf('/deep-links.js'));
});
