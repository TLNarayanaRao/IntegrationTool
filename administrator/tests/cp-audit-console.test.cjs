// Control Plane console audit: offered actions match the server's lifecycle
// rules, unrelated packages are never offered as versions, and errors surface.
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
  for(const file of ['admin.js','control-desk.js','operations-workspace.js','fleet-operations.js','production.js'])
    vm.runInContext(fs.readFileSync(web+file,'utf8'),c,{filename:file});
  c.state=vm.runInContext('state',c);
  c.toastText=()=>document.querySelector('#toast').textContent;
  return c;
}
const json=(status,body)=>Promise.resolve({ok:status<400,status,statusText:'',headers:{get:()=>null},json:async()=>body,blob:async()=>new Blob(['x'])});
const commandBar=html=>html.match(/<div class="desk-command-bar">([\s\S]*?)<\/div>/)[1];

test('inspector offers only lifecycle actions the Control Plane accepts',()=>{
  const c=controlPlane();
  vm.runInContext("desk.tab='revisions'",c);
  const bar=stateName=>commandBar(c.deskInspectorBody({id:'d',application:'A',packageId:'p',state:stateName},{revisions:[]}));
  const running=bar('RUNNING');
  assert.match(running,/data-desk-action="stop"/);assert.match(running,/data-desk-action="restart"/);
  assert.match(running,/data-desk-action="undeploy" disabled/,'a running deployment cannot be undeployed (server returns 409)');
  assert.doesNotMatch(running,/data-desk-action="start"/);
  const failed=bar('FAILED');
  assert.match(failed,/data-desk-action="stop"/,'stop is how surviving workers of a FAILED deployment are cleaned up');
  assert.match(failed,/data-desk-action="start"/);assert.match(failed,/data-desk-action="undeploy">/);
  const deployed=bar('DEPLOYED');
  assert.doesNotMatch(deployed,/data-desk-action="stop"/);assert.match(deployed,/data-desk-action="undeploy">/);
  assert.match(bar('UNDEPLOYED'),/data-desk-delete/);
});

test('bulk stop eligibility matches the server (DEPLOYED refused, FAILED allowed)',()=>{
  const c=controlPlane();
  c.state.session={teamId:'technology-team',roles:['Owner']};
  assert.equal(c.opsEligible({state:'DEPLOYED',teamId:'t'},'stop'),false);
  assert.equal(c.opsEligible({state:'FAILED',teamId:'t'},'stop'),true);
  assert.equal(c.opsEligible({state:'RUNNING',teamId:'t'},'stop'),true);
});

test('rolling redeploy never offers packages of other applications',()=>{
  const c=controlPlane();
  vm.runInContext("desk.tab='configuration'",c);
  c.state.applications=[{packageId:'other:1',teamId:'t',target:'on-prem',environments:['qa']},
    {packageId:'orders:2',teamId:'t',target:'on-prem',applicationId:'orders',environments:['qa']}];
  const legacy=c.deskInspectorBody({id:'d',application:'A',packageId:'legacy:1',teamId:'t',target:'on-prem',state:'RUNNING',dataPlaneId:'localhost',environment:'qa'},{});
  assert.doesNotMatch(legacy,/other:1|orders:2/);
  const current=c.deskInspectorBody({id:'d',application:'A',packageId:'orders:1',applicationId:'orders',teamId:'t',target:'on-prem',state:'RUNNING',dataPlaneId:'localhost',environment:'qa'},{});
  assert.match(current,/value="orders:2"/);assert.doesNotMatch(current,/other:1/);
});

test('production downloads show readable validation errors',async()=>{
  const c=controlPlane({fetch:()=>json(422,{detail:[{loc:['query','format'],msg:'Input should be json or csv'}]})});
  await assert.rejects(c.prodDownload('/api/production/audit-ledger/export','x.json'),error=>{
    assert.doesNotMatch(error.message,/object Object/);assert.match(error.message,/format: Input should be json or csv/);return true;});
});

test('action dialogs report a failed lookup instead of an unhandled rejection',async()=>{
  const c=controlPlane({fetch:()=>json(404,{detail:'Deployment not found'})});
  await c.deployExisting('gone');
  assert.equal(c.toastText(),'Deployment not found');
  c.document.querySelector('#toast').textContent='';
  await c.deleteDeployment('gone');
  assert.equal(c.toastText(),'Deployment not found');
});

test('application actions disable undeploy while the deployment runs',async()=>{
  const c=controlPlane({fetch:url=>json(200,url.includes('/revisions/')?[]:{id:'d',application:'A',packageId:'p',state:'RUNNING'})});
  await c.applicationActions('d');
  const html=c.document.querySelector('#applicationActionsContent').innerHTML;
  assert.match(html,/disabled title="Stop the deployment before undeploying it" onclick="lifecycle\(&quot;d&quot;,'undeploy'\)/);
});
