const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';

function context(){
  const calls=[];
  const c=vm.createContext({state:{view:'applications'},esc,calls,toast(){},q:()=>null,CSS:{escape:x=>x},setTimeout,setInterval:()=>0,pageMeta:{},render(){return 'base'},setStats(){},noAction(){},confirm:()=>true,controlPlaneKey:'',URLSearchParams,status:x=>String(x),fmt:x=>String(x??''),
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:()=>'',
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[]},
    api:async url=>{calls.push(url);return {}}});
  vm.runInContext('async function details(id){calls.push("details:"+id);return "base"}function renderApplications(){calls.push("applications");return "rendered"}',c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/app-logging.js','utf8'),c);
  return c;
}
const view=(extra={})=>({deploymentId:'d1',deployment:null,default:{maxFileSizeMb:10,maxFiles:5},effective:{maxFileSizeMb:2.5,maxFiles:1},source:'deployment',
  limits:{minFileSizeMb:0.1,maxFileSizeMb:1024,minFiles:1,maxFiles:100},applies:hostile,enforcement:{mode:'engine',message:hostile},canEdit:true,canEditDefault:true,...extra});

test('the deployment section escapes API text and shows the effective limits',()=>{
  const c=context();c.logView=view();
  const html=vm.runInContext('appLogSection(logView)',c);
  assert.ok(!html.includes('<img'));assert.ok(html.includes('&lt;img'));
  assert.ok(html.includes('2.5 MB'));assert.ok(html.includes('This deployment'));assert.ok(html.includes('10 MB × 5 files'));
  assert.ok(html.includes('data-app-log="edit"'));assert.ok(html.includes('data-app-log="default"'));
});

test('viewers and delivery teams get no edit buttons they cannot use',()=>{
  const c=context();c.logView=view({canEdit:false,canEditDefault:false,source:'default'});
  const html=vm.runInContext('appLogSection(logView)',c);
  assert.ok(!html.includes('data-app-log='));assert.ok(html.includes('Control Plane default'));
  c.logManager=view({canEditDefault:false});
  const manager=vm.runInContext('appLogSection(logManager)',c);
  assert.ok(manager.includes('data-app-log="edit"'));assert.ok(!manager.includes('data-app-log="default"'));
});

test('form fields carry the server limits and allow decimal sizes',()=>{
  const c=context();
  const html=vm.runInContext('appLogFields({maxFileSizeMb:5,maxFiles:10},{minFileSizeMb:0.1,maxFileSizeMb:1024,minFiles:1,maxFiles:100})',c);
  assert.match(html,/name="maxFileSizeMb" type="number"[^>]*min="0.1" max="1024" step="any"[^>]*value="5"/);
  assert.match(html,/name="maxFiles" type="number"[^>]*min="1" max="100" step="1"[^>]*value="10"/);
  assert.equal(vm.runInContext('appLogText({maxFileSizeMb:1,maxFiles:1})',c),'1 MB × 1 file');
});

test('details and the Applications view keep their behaviour when wrapped',async()=>{
  const c=context();
  assert.equal(await vm.runInContext('details("d1")',c),'base');
  assert.equal(vm.runInContext('renderApplications()',c),'rendered');
  assert.ok(c.calls.includes('details:d1'));assert.ok(c.calls.includes('applications'));
});
