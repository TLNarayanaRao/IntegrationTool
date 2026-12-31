// Round 28: Capacity and Health scorecards stay usable with thousands of deployments.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8').replace(/\r\n/g,'\n');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='"><img src=x onerror=alert(1)>';
const count=(text,part)=>text.split(part).length-1;

function page(file,answers){
  const c=vm.createContext({state:{view:'',session:{teamId:'technology-team',roles:[]},deployments:[],dataPlanes:[],teams:[]},pageMeta:{},render(){},esc,q:()=>null,fmt:x=>String(x??'—'),status:x=>`<i>${esc(x)}</i>`,
    panel:(title,sub,body)=>`<section>${title}|${body}</section>`,metric:(...x)=>x.join(),setStats(){},noAction(){},deskDuration:String,URLSearchParams,setInterval(){},setTimeout(){},controlPlaneKey:'',toast(){},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[]},api:async url=>answers[url.split('?')[0]]});
  vm.runInContext(web('production.js'),c);vm.runInContext(web(file),c);return c;
}
const jobs={jobs:0,errorRatePercent:null},queue={inFlight:0,startersWaiting:0,openFailedJobs:0,pendingCommands:0,breakersOpen:[]};
const deployment=(index,extra={})=>({id:`d${index}`,application:`App ${index}`,environment:'dev',dataPlaneId:'p',state:'RUNNING',jobs,queue,metricsEnabled:true,...extra});
const plane=(index,extra={})=>({id:`p${index}`,name:`Machine ${index}`,status:'ONLINE',deployments:1,running:1,jobs,queue,trend:[],host:null,...extra});
const capacity=(planes,deployments)=>page('runtime-ops.js',{'/api/runtime-ops/capacity':{planes,deployments,hostMetrics:true}});
const many=(size,make)=>Array.from({length:size},(_,index)=>make(index));

test('capacity: 3,000 deployments and 200 machines are shown 25 at a time',async()=>{
  const c=capacity(many(200,plane),many(3000,deployment));let html=await vm.runInContext('ROPS_RENDER.capacity()',c);
  assert.equal(count(html,'<tr><td>'),25);assert.equal(count(html,'rops-card"'),25);
  assert.match(html,/3000 deployments/);assert.match(html,/200 machines/);assert.match(html,/Showing 25 of 3000/);
  vm.runInContext('rops.find.capacity.shown=50',c);html=await vm.runInContext('ROPS_RENDER.capacity()',c);
  assert.equal(count(html,'<tr><td>'),50);assert.equal(count(html,'rops-card"'),25,'the two lists have their own size');
});
test('capacity: search and "needs attention" work for both lists',async()=>{
  const c=capacity([plane(1),plane(2,{status:'OFFLINE'}),plane(3,{queue:{...queue,breakersOpen:['x']}})],
    [deployment(1),deployment(2,{state:'FAILED'}),deployment(3,{queue:{...queue,openFailedJobs:2}}),deployment(4,{jobs:{jobs:5,errorRatePercent:20}})]);
  vm.runInContext("rops.find.capacity.problems=true;rops.find.machines.problems=true",c);
  let html=await vm.runInContext('ROPS_RENDER.capacity()',c);
  assert.ok(!html.includes('App 1<')&&html.includes('App 2<')&&html.includes('App 3<')&&html.includes('App 4<'));
  assert.ok(!html.includes('Machine 1<')&&html.includes('Machine 2<')&&html.includes('Machine 3<'));
  vm.runInContext(`rops.find.capacity={q:${JSON.stringify(hostile)},problems:false,shown:25};rops.find.machines={q:'machine 2',problems:false,shown:25}`,c);
  html=await vm.runInContext('ROPS_RENDER.capacity()',c);
  assert.match(html,/0 of 4 deployments/);assert.match(html,/Nothing matches this search/);assert.match(html,/1 of 3 machines/);assert.ok(!html.includes('<img'));
});
test('capacity: without machines and deployments the page says so and has no search',async()=>{
  const html=await vm.runInContext('ROPS_RENDER.capacity()',capacity([],[]));
  assert.match(html,/No machines\./);assert.match(html,/No deployments\./);assert.ok(!html.includes('data-key='));
});

const card=(index,extra={})=>({deploymentId:`d${index}`,application:`App ${index}`,environment:'dev',dataPlaneId:'p',state:'RUNNING',health:'HEALTHY',score:100,grade:'A',factors:[],...extra});
const scores=cards=>page('reliability.js',{'/api/reliability/scorecards':{scorecards:cards,summary:{average:90,grades:{A:1},needsAttention:0,scored:1}}});
const showScores=c=>vm.runInContext('REL_RENDER.scorecards()',c);
test('scorecards: 3,000 deployments are shown 25 at a time and the rest is announced',async()=>{
  const c=scores(many(3000,card));let html=await showScores(c);
  assert.equal(count(html,'data-rel="score-details"'),25);assert.match(html,/Showing 25 of 3000/);assert.match(html,/3000 deployments/);
  vm.runInContext('relLoad=async()=>{}',c);await vm.runInContext("REL_ACTIONS['score-more']()",c);html=await showScores(c);
  assert.equal(count(html,'data-rel="score-details"'),50);
  vm.runInContext('rel.score.shown=3000',c);assert.ok(!(await showScores(c)).includes('score-more'));
});
test('scorecards: the search finds application, machine and finding; its text stays text',async()=>{
  const c=scores([card(1),card(2,{factors:[{severity:'info',penalty:5,detail:'8 failed job(s) waiting',hint:''}]}),card(3,{dataPlaneId:'linux-09'})]);
  for(const [q,name] of [['APP 1','App 1'],['failed waiting','App 2'],['linux-09 dev','App 3']]){
    vm.runInContext(`rel.score.q=${JSON.stringify(q)}`,c);const html=await showScores(c);
    assert.match(html,/1 of 3 deployments/);assert.ok(html.includes(name));
  }
  vm.runInContext(`rel.score.q=${JSON.stringify(hostile)}`,c);const html=await showScores(c);
  assert.match(html,/Nothing matches this search/);assert.ok(!html.includes('<img'));
});
test('the findings of a scorecard name pages that exist in the menu',()=>{
  const source=fs.readFileSync(path.join(path.dirname(__dirname),'app','scorecards.py'),'utf8'),console_=web('index.html')+web('production.js')+web('runtime-ops.js')+web('delivery.js')+web('insight-hub.js');
  assert.ok(!source.includes('Production runtime →'));
  for(const [,area] of source.matchAll(/"([A-Z][\w& ]+) → /g))assert.ok(console_.includes(area)||console_.includes(area.replace('&','&amp;')),area);
});
