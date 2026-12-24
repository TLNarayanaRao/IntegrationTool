const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const h='<img src=x onerror=alert(1)>';
const cell=(extra={})=>({versions:[{version:h,deployments:2,running:1}],mixed:false,behind:null,...extra});
const versions={environments:['dev',h],total:2,applications:[
  {teamId:h,application:h,environments:{dev:cell(),[h]:cell({mixed:true,behind:h})},latest:h,latestDeployed:false},
  {teamId:'t',application:'Quiet',environments:{dev:cell()},latest:null,latestDeployed:true}]};
const settings={query:h,total:9,searched:3,applications:1,results:[
  {teamId:h,application:h,packageId:h,environment:h,key:h,value:h,secret:false,deployments:1},
  {teamId:'t',application:'a',packageId:'p',environment:'dev',key:'k',value:null,secret:true,deployments:1}]};
function context(){
  const urls=[];
  const c=vm.createContext({state:{view:'operationsDesk',session:{teamId:'technology-team',roles:['Owner']},deployments:[{environment:h}],teams:[]},esc,urls,fmt:x=>String(x??''),status:x=>esc(x),location:{origin:'https://cp.test'},
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2>${a}${b}</section>`,metric:()=>'',setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){},load:async()=>{},confirm:()=>true,controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,clearTimeout,
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},api:async url=>{urls.push(url);return url.includes('/versions')?versions:settings}});
  for(const name of ['production.js','reliability.js','operations-desk.js','operations-knowledge.js','fleet-lookup.js'])vm.runInContext(web(name),c);
  return c;
}

test('versions and settings escape hostile values and hide secrets',async()=>{
  const c=context(),matrix=await vm.runInContext('OPD_RENDER.versions()',c);
  assert.ok(!matrix.includes('<img')&&matrix.includes('&lt;img')&&matrix.includes('behind')&&matrix.includes('not deployed'));
  vm.runInContext('opl.behindOnly=true',c);
  assert.ok(!(await vm.runInContext('OPD_RENDER.versions()',c)).includes('Quiet'));
  const empty=await vm.runInContext('OPD_RENDER.settings()',c);
  assert.ok(empty.includes('Enter a host name')&&!c.urls.some(url=>url.includes('/settings')));
  vm.runInContext("opl.query='a&b'",c);
  const found=await vm.runInContext('OPD_RENDER.settings()',c);
  assert.ok(!found.includes('<img')&&found.includes('Secret, not shown')&&found.includes('first 2 of 9'));
  assert.ok(c.urls.at(-1).includes('q=a%26b'));
});

test('every team can open both tabs and tab names are unique',()=>{
  const tabs=vm.runInContext('OPD_TABS.map(x=>[x[0],x[2]].join())',context());
  assert.ok(tabs.includes('versions,false')&&tabs.includes('settings,false'));
  assert.equal(new Set(tabs).size,tabs.length);
});

test('a slow answer of the tab before does not replace the counters of the open tab',async()=>{
  const c=context(),shown=[];
  c.setStats=values=>shown.push(values.length);c.q=()=>({innerHTML:''});
  let release;const gate=new Promise(done=>{release=done}),original=c.api;
  c.api=async url=>{if(url.includes('/versions'))await gate;return original(url)};
  const slow=vm.runInContext("opd.tab='versions';opdLoad()",c);
  vm.runInContext("opl.query='x'",c);
  await vm.runInContext("opd.tab='settings';opdLoad()",c);
  release();await slow;
  assert.deepEqual(shown,[3]);
});