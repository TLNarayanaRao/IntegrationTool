// Admin account, team sign-in policy and per-area access (access-admin.js).
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';

function context(account,{delivery=false}={}){
  const content={innerHTML:'',listeners:[],addEventListener(name,fn){this.listeners.push(fn)},insertAdjacentHTML(_,html){this.innerHTML=html+this.innerHTML},querySelector:()=>null};
  const calls=[],asked=[];
  const c=vm.createContext({esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2>${b}${a}</section>`,
    state:{view:'access',teams:[],session:delivery?{teamKind:'delivery',sections:{applications:'manage',environments:'view',logs:'none'}}:{}},
    isTechnology:()=>!delivery,q:s=>s==='#content'?content:null,renderAccess(){content.innerHTML='base'},renderTeams(){},openTeam(){},toast(){},load:async()=>{},
    confirm:text=>{asked.push(text);return true},prodJson:async(...args)=>{calls.push(args);return {}},
    api:async url=>url==='/api/auth/admin'?account:{sections:[{id:'applications',name:hostile,description:'d'},{id:'environments',name:'Environments & secrets',description:'d'}]},
    document:{addEventListener(){},querySelectorAll:()=>[]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/access-admin.js','utf8'),c);
  return {c,content,calls,asked};
}
const account=(change={},policy={})=>({configured:true,username:hostile,displayName:hostile,...change,policy:{teamKeysEnabled:true,ready:true,activeTeamKeys:2,realms:1,teamsWithoutGroups:[{id:'t',name:hostile}],...policy}});

test('the access page shows the Admin and the key policy, escaped',async()=>{
  const {c,content}=context(account());
  await vm.runInContext('renderAccess()',c);
  assert.match(content.innerHTML,/Admin account/);assert.match(content.innerHTML,/Turn access keys off/);
  assert.ok(content.innerHTML.includes('&lt;img'));assert.ok(!content.innerHTML.includes('<img'));
  const empty=context(account({configured:false},{teamKeysEnabled:false}));
  await vm.runInContext('renderAccess()',empty.c);
  assert.match(empty.content.innerHTML,/Create Admin account/);assert.match(empty.content.innerHTML,/Allow access keys again/);
});

test('turning keys off names the teams that lose access and asks first',async()=>{
  const {c,calls,asked}=context(account());
  await vm.runInContext('loadAccessAdmin()',c);
  await vm.runInContext('setTeamKeys(false)',c);
  assert.ok(asked[0].includes(hostile));
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[['/api/auth/policy',{teamKeysEnabled:false},'PUT']]);
  c.confirm=()=>false;
  await vm.runInContext('setTeamKeys(false)',c);
  assert.equal(calls.length,1);
});

test('areas and presets cover every section and escape names',async()=>{
  const {c}=context(account());
  await vm.runInContext('loadAccessAdmin()',c);
  const html=vm.runInContext("sectionRows({environments:'view'})",c);
  assert.ok(!html.includes('<img'));
  assert.match(html,/name="section-environments" value="view" checked/);assert.match(html,/name="section-applications" value="manage" checked/);
  assert.deepEqual({...vm.runInContext("presetLevels('apps')",c)},{applications:'manage',environments:'view'});
  assert.deepEqual({...vm.runInContext("presetLevels('view')",c)},{applications:'view',environments:'view'});
});

test('a delivery user has only the areas the Admin allowed',()=>{
  const {c}=context(account(),{delivery:true});
  assert.equal(vm.runInContext("accessLevel('applications')",c),'manage');
  assert.equal(vm.runInContext("accessLevel('environments')",c),'view');
  assert.equal(vm.runInContext("accessLevel('logs')",c),'none');
  assert.equal(vm.runInContext("accessLevel('dataPlanes')",c),'none');
});
