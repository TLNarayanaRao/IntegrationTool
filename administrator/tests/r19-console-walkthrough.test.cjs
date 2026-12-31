// Bugs found by using every Control Plane page in a laptop-sized window (24 Dec 2026).
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const web=file=>fs.readFileSync(__dirname+'/../web/'+file,'utf8').replace(/\r\n/g,'\n');
const admin=web('admin.js'),css=web('operations-workspace.css'),html=web('index.html');
const line=start=>{const found=admin.split('\n').find(x=>x.startsWith(start));assert.ok(found,start);return found};

async function topology(metrics){
  const stats=[],elements={'#pageActions':{},'#content':{}};
  const replies={'/api/operator/runtime-tree':{dataPlanes:[{name:'linux-01',status:'ONLINE',capabilities:[{name:'Integration Runtime',namespace:'orders',version:'1.0.0',applications:[{application:'Orders',environment:'dev',state:'RUNNING',instances:[]}]}]},{name:'spare',status:'ONLINE',capabilities:[]}]},
    '/api/operator/metrics':metrics,'/api/operator/commands?limit=30':[],'/api/alerts':[]};
  const c=vm.createContext({state:{view:'operations'},api:async url=>replies[url],q:id=>elements[id],esc:x=>String(x??''),status:x=>x,fmt:x=>x,noAction(){},setStats:x=>stats.push(x),
    metric:(value,label)=>`${value} ${label}`,panel:(title,subtitle,body)=>`[${title}|${subtitle}]${body}`});
  vm.runInContext(line('async function renderOperations()'),c);
  await vm.runInContext('renderOperations()',c);
  return {stats:JSON.parse(JSON.stringify(stats)),content:elements['#content'].innerHTML};
}

test('Runtime topology shows its own figures, never those of the page before',async()=>{
  const {stats,content}=await topology({instances:1,running:1});
  assert.deepEqual(stats[0],[],'cleared before loading');
  assert.deepEqual(stats.at(-1),['2 DATA PLANES','1 CAPABILITIES','1 APPLICATIONS','0 ALERT RULES']);
  assert.ok(content.includes('topology-capability'));
});

test('a success rate is shown only once a job has finished',async()=>{
  assert.ok((await topology({instances:1})).content.includes('1 instances · no finished jobs yet'));
  assert.ok((await topology({instances:1,completed:3,failed:1,successRate:75})).content.includes('1 instances · 75% success rate'));
});

test('the version label reads correctly for releases and development builds',()=>{
  const c=vm.createContext({});vm.runInContext(line('function versionLabel('),c);
  assert.deepEqual([...vm.runInContext("['1.4.0','development','',null].map(versionLabel)",c)],['v1.4.0','development build','version unknown','version unknown']);
  assert.ok(!html.includes('Control plane v<span'));
});

test('side menu rows are sized from the number of entries, and the open page is kept in view',()=>{
  const entries=html.match(/data-view="/g).length,rule=css.match(/calc\(\(100vh - 178px\) \/ (\d+) - 2px\)/);
  assert.equal(Number(rule[1]),entries,'update the divisor when a page is added');
  assert.match(admin,/button\.classList\.add\('active'\);button\.scrollIntoView\?\.\(\{block:'nearest'/);
});

test('boxes with fixed dark colours follow the theme',()=>{
  for(const name of ['.notice','.desk-host-metrics > div','.gov-level','.ih-log-list','.task-inventory article','.scope-grid label'])
    assert.ok(css.split('\n').some(x=>x.startsWith('html[data-cp-theme] :is(')&&x.includes(name)&&x.includes('background:var(--ops-')),name);
  assert.match(css,/data-cp-theme="light"\] :is\(\.dlv-severity\.critical/);
});

test('heading buttons keep their size, and a table action cell stays a table cell',()=>{
  assert.match(css,/\.panel-title > button \{ flex:0 0 auto;white-space:nowrap; \}/);
  assert.match(css,/td\.prod-row-actions \{ display:table-cell; \}/);
});
