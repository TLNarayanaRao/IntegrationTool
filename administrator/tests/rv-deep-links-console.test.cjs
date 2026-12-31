const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8');
function context(hash,{hidden=[],session={}}={}){
  const listeners={},log=[],views=['home','reliability','production','audit','applicationMonitoring'];
  const c=vm.createContext({setTimeout:fn=>fn(),location:{hash},log,listeners,state:{view:'home',session},
    pageMeta:Object.fromEntries(views.map(view=>[view,['',view,'']])),q:()=>({textContent:'Page'}),
    history:{pushState:(a,b,link)=>{log.push(['push',link]);c.location.hash=link},replaceState:(a,b,link)=>{log.push(['replace',link]);c.location.hash=link}}});
  c.window={addEventListener:(name,fn)=>{listeners[name]=fn}};
  const buttons=views.map(view=>({dataset:{view},hidden:hidden.includes(view),click(){c.state.view=view;vm.runInContext('render()',c)}}));
  c.document={title:'',addEventListener:(name,fn)=>{listeners[name]=fn},querySelectorAll:selector=>selector.startsWith('#nav')?buttons:[]};
  const names=['ih:IH','gov:GOV','prod:PROD','rops:ROPS','chg:CHG','apim:APIM','dlv:DLV','rel:REL','opd:OPD'];
  vm.runInContext(names.map(pair=>{const [a,b]=pair.split(':');return `const ${a}={tab:'first'},${b}_RENDER={first(){},second(){}};`}).join('')+'const am={selected:""},amLink={get tab(){return am.selected},set tab(id){am.selected=id}};function render(){log.push(["render",state.view])}',c);
  vm.runInContext(web('deep-links.js'),c);
  return {c,run:code=>vm.runInContext(code,c),listeners,log};
}
const signedIn="state.session={teamId:'technology-team'};render()";

test('a refresh opens the page and tab of the address once the session is known',()=>{
  const {c,run}=context('#/reliability/second');
  run('render()');
  assert.equal(c.location.hash,'#/reliability/second');
  assert.equal(c.state.view,'home');
  run(signedIn);
  assert.equal(c.state.view,'reliability');
  assert.equal(run('rel.tab'),'second');
  assert.equal(c.location.hash,'#/reliability/second');
});

test('a page whose lists arrived before the last script still opens the linked page',()=>{
  const {c,run}=context('#/reliability/second',{session:{teamId:'technology-team'}});
  assert.equal(c.state.view,'reliability');assert.equal(run('rel.tab'),'second');
  assert.equal(c.location.hash,'#/reliability/second');
});

test('changing the page or tab updates the address and Back returns',()=>{
  const {c,run,listeners,log}=context('');
  run(signedIn);
  assert.equal(c.location.hash,'#/home');
  run("state.view='production';render()");
  run("prod.tab='second'");listeners.click({target:{closest:()=>true}});
  assert.deepEqual(log.filter(x=>x[0]==='push').map(x=>x[1]),['#/production/first','#/production/second']);
  c.location.hash='#/production/first';listeners.popstate();
  assert.equal(run('prod.tab'),'first');
  assert.match(c.document.title,/MINA Control Plane/);
});

test('an opened application is part of the address, and Back returns to the list',()=>{
  const id='1f0c9a52-7b1e-4c55-9d3a-0b8f6c1d2e3f',{c,run,listeners}=context(`#/applicationMonitoring/${id}`);
  run(signedIn);
  assert.equal(run('am.selected'),id);assert.equal(c.location.hash,`#/applicationMonitoring/${id}`);
  c.location.hash='#/applicationMonitoring';listeners.popstate();
  assert.equal(run('am.selected'),'');assert.equal(c.state.view,'applicationMonitoring');
});

test('unknown, malformed and hidden pages are ignored',()=>{
  for(const hash of ['#/nowhere','#/constructor','#/reliability/<img>','#/__proto__','#x']){
    const {c,run}=context(hash);run(signedIn);
    assert.equal(c.state.view,'home');assert.equal(c.location.hash,'#/home');
  }
  const {c,run}=context('#/production/constructor');run(signedIn);
  assert.equal(c.state.view,'production');assert.equal(run('prod.tab'),'first');
  const blocked=context('#/audit',{hidden:['audit']});blocked.run(signedIn);
  assert.equal(blocked.c.state.view,'home');assert.equal(blocked.c.location.hash,'#/home');
});

test('the page loads the links after every console section',()=>{
  const html=web('index.html');
  assert.ok(html.indexOf('/deep-links.js')>html.indexOf('/fleet-lookup.js'));
});
