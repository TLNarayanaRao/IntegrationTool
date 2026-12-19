// Control Plane web audit: escaping, error messages, paging, and dialog layout.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const web=__dirname+'/../web/';

function element(selector){
  const el={selector,innerHTML:'',textContent:'',value:'',hidden:false,disabled:false,checked:false,open:false,style:{},dataset:{},
    classList:{add(){},remove(){},toggle(){},contains:()=>false},children:[],
    addEventListener(){},removeEventListener(){},showModal(){el.open=true},close(){el.open=false},focus(){},select(){},click(){},remove(){},reset(){},
    closest:()=>element('closest'),querySelector:s=>element(s),querySelectorAll:()=>[],append(...items){el.children.push(...items)},appendChild(item){el.children.push(item)},prepend(){},
    insertAdjacentHTML(position,html){el.innerHTML+=html},toggleAttribute(){},setAttribute(){},getAttribute:()=>null,hasAttribute:()=>false,replaceChildren(){}};
  return el;
}

function controlPlane({fetch}={}){
  const elements=new Map(),storage=new Map([['mina-control-plane-key','test-key']]);
  const document={visibilityState:'visible',body:element('body'),documentElement:element('html'),activeElement:null,
    querySelector(selector){if(!elements.has(selector))elements.set(selector,element(selector));return elements.get(selector)},
    querySelectorAll:()=>[],createElement:tag=>element(tag),addEventListener(){}};
  const c=vm.createContext({document,console,URLSearchParams,FormData:class{append(){}},Blob,
    localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
    matchMedia:()=>({matches:false,addEventListener(){}}),setInterval:()=>0,clearInterval(){},setTimeout:()=>0,clearTimeout(){},
    URL:{createObjectURL:()=>'blob:x',revokeObjectURL(){}},navigator:{},confirm:()=>true,location:{reload(){}},
    AbortController,AbortSignal,fetch:fetch||(()=>new Promise(()=>{}))});
  c.window=c;
  for(const file of ['admin.js','control-desk.js','operations-workspace.js','fleet-operations.js'])
    vm.runInContext(fs.readFileSync(web+file,'utf8'),c,{filename:file});
  c.state=vm.runInContext('state',c);
  c.content=()=>document.querySelector('#content').innerHTML;
  c.toastText=()=>document.querySelector('#toast').textContent;
  return c;
}
const json=(status,body)=>Promise.resolve({ok:status<400,status,statusText:'',json:async()=>body,blob:async()=>new Blob(['x'])});
const XSS='<img src=x onerror=alert(1)>';

test('API errors render FastAPI validation arrays and objects as readable text',async()=>{
  const c=controlPlane({fetch:()=>json(422,{detail:[{loc:['body','instances'],msg:'Input should be less than 101',type:'less_than'}]})});
  await assert.rejects(vm.runInContext("api('/api/x')",c),error=>{
    assert.doesNotMatch(error.message,/object Object/);assert.match(error.message,/instances: Input should be less than 101/);return true;});
  assert.equal(c.apiErrorText({message:'Conflict'}),'Conflict');
  assert.equal(c.apiErrorText(undefined,'HTTP 500'),'HTTP 500');
  const plain=controlPlane({fetch:()=>json(503,null)});
  await assert.rejects(vm.runInContext("api('/api/x')",plain),/HTTP 503/);
});

test('audit trail survives missing outcomes, escapes details, and pages 5000 events',()=>{
  const c=controlPlane();
  c.state.audit=Array.from({length:5000},(_,i)=>({time:'2026-01-01T00:00:00Z',outcome:i===0?null:'success',action:XSS,target:'t',detail:'d'}));
  c.renderAudit();
  const html=c.content();
  assert.doesNotMatch(html,/<img/);
  assert.equal((html.match(/<time>/g)||[]).length,100);
  assert.match(html,/data-show-more="audit"/);assert.match(html,/Showing 100 of 5000/);
  vm.runInContext("listLimits.audit=200",c);c.renderAudit();
  assert.equal((c.content().match(/<time>/g)||[]).length,200);
});

test('main inventory views are capped for large fleets',()=>{
  const c=controlPlane();
  c.state.principals=Array.from({length:450},(_,i)=>({id:`p${i}`,name:i?`user ${i}`:null,type:'user',teamId:'t'}));
  c.renderAccess();
  assert.equal((c.content().match(/class="principal"/g)||[]).length,100);
  c.state.applications=Array.from({length:500},(_,i)=>({packageId:`p:${i}`,applicationName:`a${i}`,teamId:'t',environments:['qa']}));
  c.renderEnvironments();
  assert.equal((c.content().match(/<article class="card">/g)||[]).length,100);
});

test('runtime log viewer joins lines with real newlines',async()=>{
  const c=controlPlane({fetch:url=>json(200,url.includes('/logs')?[{instanceId:'one',lines:['first','second']}]:{application:'a',packageId:'p',environment:'qa'})});
  await c.viewLogs('dep');
  const html=c.document.querySelector('#applicationLogsContent').innerHTML;
  assert.match(html,/first\nsecond/);assert.doesNotMatch(html,/first\\n/);
});

test('profile export and backup download send the credential and show server detail',async()=>{
  const calls=[];
  const c=controlPlane({fetch:(url,options={})=>{calls.push({url,options});return json(403,{detail:'Team access denied'})}});
  await c.exportProfile('app:1','team','qa');
  assert.equal(calls.at(-1).options.headers['X-Admin-Key'],'test-key');
  assert.equal(c.toastText(),'Team access denied');
  await c.downloadBackup('dep/1');
  assert.match(calls.at(-1).url,/dep%2F1/);
  assert.equal(c.toastText(),'Team access denied');
});

test('lifecycle and inspect requests encode deployment identifiers',async()=>{
  const calls=[];
  const c=controlPlane({fetch:url=>{calls.push(url);return json(500,{detail:'boom'})}});
  vm.runInContext('load=async()=>{}',c);
  await c.lifecycle('a/b?c','start');
  assert.ok(calls.includes('/api/deployments/a%2Fb%3Fc/start'));
  assert.equal(c.toastText(),'boom');
  await c.dataPlaneDetails('x/y');
  assert.ok(calls.includes('/api/data-planes/x%2Fy'));
});

test('agent and package supplied counts are escaped',async()=>{
  const c=controlPlane({fetch:url=>json(200,url.includes('/revisions/')?[{revision:XSS,action:'a',time:null,actor:'x'}]
    :{applicationName:'n',target:XSS,fileCount:XSS,sha256:'abc',tasks:[{name:'t',id:'i',activityCount:XSS,starter:true}],environments:[]})});
  await c.packageDetails('a:1','team');
  assert.doesNotMatch(c.document.querySelector('#detailsContent').innerHTML,/<img/);
  assert.doesNotMatch(c.executionRows([{name:'n',total:1,completed:XSS,failed:0}],''),/<img/);
  const metrics=c.deskMetricsBody({enabled:true,supported:true,count:XSS,failed:XSS,activities:[{activityName:'a',taskId:'t',count:XSS,failed:XSS,minMs:1,averageMs:1,maxMs:1,totalMs:1}]});
  assert.doesNotMatch(metrics,/<img/);
});

test('deployment inspector history is capped and empty state values do not crash',()=>{
  const c=controlPlane();
  vm.runInContext("desk.tab='revisions'",c);
  const revisions=Array.from({length:600},(_,i)=>({revision:i,action:'save',time:null}));
  const html=c.deskInspectorBody({id:'d',application:'A',packageId:'p',state:'RUNNING'},{revisions});
  assert.equal((html.match(/data-desk-revert=/g)||[]).length,100);
  assert.match(html,/100 of 600/);
  c.state.deployments=[{id:'x',application:'A'}];c.state.dataPlanes=[];c.state.capabilities=[];c.state.observability={};
  assert.doesNotThrow(()=>c.renderControlDeskHome());
});

test('fleet views tolerate missing worker and namespace arrays and cap worker cards',async()=>{
  const workers=Array.from({length:300},(_,i)=>({instanceId:`w${i}`,deploymentId:'d',application:'a',state:'RUNNING',machine:'m'}));
  let body={};
  const c=controlPlane({fetch:()=>json(200,body)});
  c.state.view='workers';
  await c.renderRuntimeWorkers();
  assert.doesNotMatch(c.content(),/failure/);
  body={workers};await c.renderRuntimeWorkers();
  assert.equal((c.content().match(/fleet-worker/g)||[]).length,100);
  c.state.teams=[{id:'t',name:'T',kind:'delivery',status:'ACTIVE'}];c.state.session={};
  assert.doesNotThrow(()=>c.renderFleetTeams());
});

test('dialogs fit the viewport and keep actions reachable',()=>{
  const css=fs.readFileSync(web+'admin.css','utf8');
  assert.match(css,/dialog\{[^}]*max-height:calc\(100vh - 40px\)[^}]*overflow:auto/);
  assert.match(css,/max-height:calc\(100dvh - 24px\)/);
  assert.match(css,/dialog \.modal-actions\{[^}]*position:sticky;bottom:0/);
  const html=fs.readFileSync(web+'index.html','utf8');
  for(const [,body] of html.matchAll(/<dialog id="(\w+)"/g)) assert.ok(body);
  for(const dialog of html.match(/<dialog[\s\S]*?<\/dialog>/g)) assert.match(dialog,/data-close|method="dialog"/);
});
