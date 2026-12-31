// Round 29, console: late answers, double clicks, messages above dialogs, filters that say what they show.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8').replace(/\r\n/g,'\n');
const part=(source,start,end)=>{const from=source.indexOf(start);assert.ok(from>=0,start);const to=source.indexOf(end,from);assert.ok(to>from,end);return source.slice(from,to)};
const settle=()=>new Promise(resolve=>setImmediate(resolve));

const PAGES=[['production','PROD','prod','prod'],['api-management','APIM','apim','apiManagement'],['change-control','CHG','chg','changeControl'],['delivery','DLV','dlv','delivery'],
  ['governance','GOV','gov','governance'],['reliability','REL','rel','reliability'],['runtime-ops','ROPS','rops','runtimeOps']];
for(const [file,name,key] of PAGES)test(`${file}: the numbers of a page that was left do not replace those of the open page`,async()=>{
  const source=web(`${file}.js`),shown=[];
  const loader=source.split('\n').find(line=>line.includes(`await ${name}_RENDER[tab].call(`));assert.ok(loader);
  const view=/state\.view==='(\w+)'/.exec(loader)[1];
  let answer;const panel={};
  const c=vm.createContext({state:{view},[key]:{serial:1,tab:'t'},q:()=>panel,setStats:values=>shown.push(values),tab:'t',
    [`${name}_RENDER`]:{async t(){await new Promise(resolve=>{answer=resolve});this.setStats(['mine']);return 'HTML'}}});
  const load=()=>vm.runInContext(`(async()=>{const serial=${key}.serial,tab='t';${loader}catch(error){throw error}})()`,c);
  let done=load();await settle();c.state.view='audit';answer();await done;
  assert.deepEqual(shown,[]);assert.equal(panel.innerHTML,undefined);
  c.state.view=view;done=load();await settle();answer();await done;
  assert.deepEqual(shown,[['mine']]);assert.equal(panel.innerHTML,'HTML');
  assert.doesNotMatch(part(source,`const ${name}_RENDER={`,'\n};'),/^\s*setStats\(/m,'every tab gives its numbers to the loader');
});

test('a failed telemetry read does not replace the page opened meanwhile',async()=>{
  const nodes={'#content':{innerHTML:'',querySelector:()=>null}},source=web('control-desk.js');
  const c=vm.createContext({state:{view:'observability',session:{}},desk:{serial:0},setStats(){},metric:()=>'',esc:String,
    q:key=>nodes[key]??={},api:async()=>{throw Error('gone')}});
  vm.runInContext(part(source,'async function renderControlDeskTelemetry',"\nq('#content').addEventListener"),c);
  nodes['#content .desk-telemetry-head']={querySelector:()=>null};
  const left=c.renderControlDeskTelemetry();c.state.view='capabilities';nodes['#content'].innerHTML='CAPABILITIES';await left;
  assert.equal(nodes['#content'].innerHTML,'CAPABILITIES');
  c.state.view='observability';await c.renderControlDeskTelemetry();
  assert.match(nodes['#content'].innerHTML,/gone/);
});

test('a second click on Create rule waits for the first one',async()=>{
  const c=vm.createContext({});vm.runInContext(part(web('control-desk.js'),'async function deskOnce','\nasync function deskCreateAlert'),c);
  const button={disabled:false};let runs=0,finish;
  const run=()=>{runs++;return new Promise(resolve=>{finish=resolve})};
  const first=c.deskOnce(button,run);await c.deskOnce(button,run);
  assert.equal(runs,1);finish();await first;assert.equal(button.disabled,false);
  await assert.rejects(c.deskOnce(button,async()=>{throw Error('no')}));assert.equal(button.disabled,false,'free again after a failure');
});

test('a message is shown above an open dialog and also without popover support',()=>{
  const source=web('admin.js'),calls=[];
  const c=vm.createContext({});vm.runInContext(part(source,'function toastOnTop','\n'),c);
  let open=false;
  const el={matches:()=>open,showPopover(){open=true;calls.push('show')},hidePopover(){open=false;calls.push('hide')}};
  c.toastOnTop(el,true);c.toastOnTop(el,true);c.toastOnTop(el,false);
  assert.deepEqual(calls,['show','hide','show','hide'],'shown again, so that it is above a dialog opened later');
  assert.equal(el.popover,'manual');c.toastOnTop({},true);
  assert.match(source,/toastOnTop\(el,true\)/);
  assert.match(web('index.html'),/<div id="toast" role="status">/);
});

test('the last page of failed jobs is not left empty after its jobs were closed',async()=>{
  const source=web('runtime-ops.js'),asked=[];
  const names=['ropsButton','ropsTable','panel','field','select','input','checkbox','fmt','status'];
  const c=vm.createContext({rops:{jobs:{deploymentId:'',status:'',kind:'',deadLetter:false,q:'',offset:100,limit:50},cache:{}},esc:String,
    ropsDeployments:async()=>[],ropsCanManage:()=>false,ropsDeploymentOptions:()=>[],prodQuery:value=>{asked.push(value.offset);return ''},ROPS_KINDS:[],
    api:async()=>({items:asked.at(-1)>50?[]:[{deploymentId:'d',id:'j',taskId:'t'}],total:100,offset:asked.at(-1),limit:50,byStatus:{}}),
    ...Object.fromEntries(names.map(name=>[name,()=>'']))});
  vm.runInContext('const ROPS_RENDER={'+part(source,'  async failed(){','\n  async intake(){')+'};globalThis.R=ROPS_RENDER',c);
  await c.R.failed();
  assert.deepEqual(asked,[100,50]);assert.equal(c.rops.cache.jobs.length,1);
});

test('the console says what happens with the input of a resolved job',()=>{
  const text=part(web('runtime-ops.js'),"async 'jobs-close'","async 'intake-edit'");
  assert.match(text,/kept until the retention period ends/);assert.doesNotMatch(text,/handled outside MINA; their stored input is deleted/);
});

test('the workers page names the chosen application even when it has no worker, with its environment',()=>{
  const source=web('fleet-operations.js');
  const c=vm.createContext({state:{deployments:[{id:'a',application:'Orders',environment:'qa'},{id:'b',application:'Orders',environment:'dev'}]},
    report:{workers:[{deploymentId:'a',application:'Orders'}]},deploymentId:'b'});
  const code=part(source,'    const label = (id, name)','    const matching = ');
  const names=id=>vm.runInContext(`(()=>{const deploymentId=${JSON.stringify(id)};${code};return [...deployments.values()]})()`,c);
  assert.deepEqual([...names('b')],['Orders · qa','Orders · dev']);
  assert.deepEqual([...names('zz')],['Orders · qa','Application that no longer exists']);
});

test('worker rows offer a restart, not a suspend that changed only a label',()=>{
  const source=web('admin.js');
  assert.doesNotMatch(source,/instanceControl\([^)]*'suspend'/);assert.match(source,/Restart worker/);
});

test('dialogs fit a phone',()=>{
  const css=web('admin.css');
  assert.match(css,/\.form-grid,\.detail-grid\{grid-template-columns:minmax\(0,1fr\)\}/);
  assert.match(css,/dialog select,dialog input,dialog textarea\{max-width:100%\}/);
});
