const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const h='<img src=x onerror=alert(1)>';
const row=(extra={})=>({id:'x',kind:'freeze',label:h,title:h,detail:h,warning:'',startsAt:'2026-01-05T10:00:00+00:00',endsAt:'2026-01-05T12:00:00+00:00',active:false,overdue:false,page:'changeControl/calendar',...extra});
function context(items,total=items.length){
  const urls=[];
  const c=vm.createContext({state:{view:'operationsDesk',session:{teamId:'technology-team',roles:['Owner']},deployments:[],teams:[]},esc,urls,fmt:x=>String(x??''),status:x=>esc(x),location:{origin:'https://cp.test'},
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2>${a}${b}</section>`,metric:()=>'',setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){},load:async()=>{},confirm:()=>true,controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,clearTimeout,
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},api:async url=>{urls.push(url);return {items,total,days:14}}});
  for(const name of ['production.js','reliability.js','operations-desk.js','operations-knowledge.js','fleet-lookup.js','coming-up.js'])vm.runInContext(web(name),c);
  return c;
}

test('hostile values are escaped and entries are grouped with overdue first',async()=>{
  const c=context([row(),row({overdue:true,endsAt:null,warning:h}),row({active:true,page:''})]),html=await vm.runInContext('OPD_RENDER.upcoming()',c);
  assert.ok(!html.includes('<img')&&html.includes('&lt;img'));
  const groups=[...html.matchAll(/<h3>([^<]+) /g)].map(match=>match[1].trim());
  assert.deepEqual(groups.slice(0,2),['Overdue','Now']);
  assert.match(groups[2],/2026/);
  assert.equal(html.split('href="#/changeControl/calendar"').length,3);
  assert.ok(c.urls.some(url=>/^\/api\/operations\/upcoming\?.*days=14/.test(url)));
});

test('the filters keep what matches and explain an empty list',async()=>{
  const c=context([row({title:'Quiet'}),row({title:'Look',warning:'w'})],9);
  assert.ok((await vm.runInContext('OPD_RENDER.upcoming()',c)).includes('first 2 of 9'));
  vm.runInContext('opu.attention=true',c);
  const html=await vm.runInContext('OPD_RENDER.upcoming()',c);
  assert.ok(html.includes('Look')&&!html.includes('Quiet'));
  vm.runInContext("opu.kind='review'",c);
  assert.ok((await vm.runInContext('OPD_RENDER.upcoming()',c)).includes('Nothing matches.'));
  assert.ok((await vm.runInContext('OPD_RENDER.upcoming()',context([]))).includes('Nothing is planned'));
});

test('the tab is unique, open to every team, and loads before the page links',()=>{
  const tabs=vm.runInContext('OPD_TABS.map(x=>[x[0],x[2]].join())',context([]));
  assert.ok(tabs.includes('upcoming,false'));
  assert.equal(new Set(tabs).size,tabs.length);
  const html=web('index.html');
  assert.ok(html.indexOf('/coming-up.js')>html.indexOf('/fleet-lookup.js')&&html.indexOf('/coming-up.js')<html.indexOf('/deep-links.js'));
});
