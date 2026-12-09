const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function context(){
  const state={session:{teamId:'delivery',roles:['Application Manager']},applications:[],deployments:[],teams:[]};
  const storage=new Map();
  const c=vm.createContext({state,desk:{section:'deployments'},deskFilter:x=>x,
    localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
    esc:x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    teamName:x=>x,planeName:x=>x,status:x=>x});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/operations-workspace.js','utf8'),c);return c;
}
test('bulk eligibility respects team, role and lifecycle state',()=>{
  const c=context();c.item={id:'a',teamId:'delivery',state:'STOPPED'};
  assert.equal(vm.runInContext("opsEligible(item,'start')",c),true);
  assert.equal(vm.runInContext("opsEligible(item,'stop')",c),false);
  c.item.teamId='other';assert.equal(vm.runInContext("opsEligible(item,'start')",c),false);
  c.state.session={teamId:'delivery',roles:['Viewer']};c.item.teamId='delivery';
  assert.equal(vm.runInContext('opsCanManage(item)',c),false);
  c.state.session={teamId:'technology-team',roles:[]};assert.equal(vm.runInContext('opsCanManage(item)',c),true);
});
test('environment, team, health, attention and favorite filters compose',()=>{
  const c=context();c.state.deployments=[
    {id:'a',teamId:'delivery',environment:'qa',state:'RUNNING',health:{status:'UNRESPONSIVE'}},
    {id:'b',teamId:'delivery',environment:'qa',state:'RUNNING',health:{status:'STALE'}},
    {id:'c',teamId:'other',environment:'prod',state:'RUNNING',health:{status:'HEALTHY'}},
  ];
  vm.runInContext("ops.health='STALE';ops.attention=true",c);
  assert.equal(vm.runInContext('opsItems().map(x=>x.id).join()',c),'b');
  vm.runInContext("ops.health='UNRESPONSIVE'",c);
  vm.runInContext("ops.environment='qa';ops.team='delivery';ops.attention=true;ops.favorites=true;ops.stars.add('a')",c);
  assert.equal(vm.runInContext('opsItems().map(x=>x.id).join()',c),'a');
  vm.runInContext("ops.environment='prod'",c);assert.equal(vm.runInContext('opsItems().length',c),0);
});
test('package filters use environment profiles',()=>{
  const c=context();c.desk.section='packages';c.state.applications=[{id:'p',environments:['qa','prod']}];
  vm.runInContext("ops.environment='prod'",c);assert.equal(vm.runInContext('opsItems().length',c),1);
});
test('inventory sorts attention first and clamps the current page after removals',()=>{
  const c=context();
  c.state.deployments=Array.from({length:53},(_,i)=>({id:`deploy-${i}`,application:`Orders ${i}`,state:i===52?'FAILED':'RUNNING'}));
  assert.equal(vm.runInContext('opsPageItems(opsItems()).rows[0].id',c),'deploy-52');
  assert.equal(vm.runInContext('ops.page=2;opsPageItems(opsItems()).rows.length',c),3);
  c.state.deployments.length=25;
  assert.equal(vm.runInContext('opsPageItems(opsItems()).pages',c),1);
  assert.equal(vm.runInContext('ops.page',c),0);
});
test('inventory export uses an allowlist and guards spreadsheet formula strings',()=>{
  const c=context();
  c.state.deployments=[{id:'first',application:' =SUM(1,2)',teamId:'delivery',environment:'qa',state:'RUNNING',
    secrets:{password:'secret-value'},config:{private:true},instances:[{state:'RUNNING'}]}];
  const csv=vm.runInContext('opsInventoryCsv(opsInventoryRows(opsItems(),false))',c);
  assert.match(csv,/"' =SUM\(1,2\)"/);
  assert.doesNotMatch(csv,/secret-value|password|config/);
  assert.equal(vm.runInContext('opsInventoryRows(opsItems(),false)[0].running',c),1);
});
test('deployment logs combine text, instance and parsed severity filters',()=>{
  const c=vm.createContext({q:()=>({addEventListener(){}})});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/control-desk.js','utf8'),c);
  c.fixture=[
    {instanceId:'one',lines:['2026-12-08 13:10:03,123 ERROR Retry target unavailable','INFO Patch the error', '{"level":"WARNING","message":"Retry delayed"}']},
    {instanceId:'two',lines:['[ERROR] Retry deadline expired']},
  ];
  vm.runInContext("deskLog.rows=fixture;deskLog.query='retry';deskLog.level='ERROR';deskLog.instance='one'",c);
  assert.equal(vm.runInContext('filteredDeskLogs().map(group=>group.lines.join()).join()',c),c.fixture[0].lines[0]);
  vm.runInContext("deskLog.level='WARN';deskLog.instance=''",c);
  assert.equal(vm.runInContext('filteredDeskLogs().map(group=>group.lines.join()).join()',c),c.fixture[0].lines[2]);
  assert.equal(vm.runInContext("deskLogLevel('The word ERROR in a message is not a log prefix')",c),'');
});
test('live inventory requests no prompt and does not overwrite a newer foreground refresh',async()=>{
  const c=context();
  c.AbortController=AbortController;c.AbortSignal=AbortSignal;
  c.document={visibilityState:'visible'};
  c.state.view='applications';c.state.deployments=[{id:'old'}];
  let finish;
  c.api=(url,options,retry)=>{
    assert.equal(url,'/api/deployments');assert.equal(retry,false);assert.ok(options.signal);
    return new Promise(resolve=>{finish=resolve;});
  };
  vm.runInContext("ops.live=true;opsRefreshStatus=()=>{};opsScheduleRefresh=()=>{};renderDeskInventoryStats=()=>{throw Error('Stale update')}",c);
  const poll=vm.runInContext('opsRefreshDeployments()',c);
  c.state.deployments=[{id:'newer'}];
  finish([{id:'stale'}]);await poll;
  assert.equal(c.state.deployments[0].id,'newer');
});
test('application card escapes untrusted names and identifiers',()=>{
  const c=context();c.item={id:'" onclick="bad',application:'<script>bad</script>',teamId:'other',state:'STOPPED'};
  const html=vm.runInContext('opsCard(item)',c);
  assert.ok(!html.includes('<script>'));assert.ok(html.includes('&lt;script&gt;'));assert.ok(html.includes('disabled'));assert.ok(html.includes('&quot; onclick=&quot;bad'));
});
test('invalid or unavailable preferences are safe',()=>{
  const c=context();vm.runInContext("opsSave('stars','broken')",c);assert.equal(vm.runInContext('opsSavedStars().size',c),0);
  c.localStorage.getItem=()=>{throw Error('denied')};assert.equal(vm.runInContext("opsPreference('theme','ocean')",c),'ocean');
});
test('bulk cancel sends no requests and releases busy state',async()=>{
  const c=context();c.state.deployments=[{id:'a',teamId:'delivery',state:'STOPPED'}];
  vm.runInContext("ops.selected.add('a');opsRenderList=()=>{};opsConfirm=async()=>false",c);
  c.api=()=>{throw Error('Unexpected request')};
  await vm.runInContext("opsBulk('start')",c);assert.equal(vm.runInContext('ops.busy',c),false);
});
test('bulk checks fresh state, continues after errors, reports each target',async()=>{
  const c=context(),rows=[],calls=[];
  c.state.deployments=['a','b','c'].map(id=>({id,application:id,environment:'qa',teamId:'delivery',state:'STOPPED'}));
  vm.runInContext("ops.selected=new Set(['a','b','c']);opsRenderList=()=>{};opsConfirm=async()=>true",c);
  c.document={body:{append(){}},createElement:()=>({setAttribute(){},addEventListener(){},showModal(){},querySelector:s=>s==='#opsResults'?{append:r=>rows.push(r.textContent)}:{textContent:''}})};
  c.api=async(url,options)=>{calls.push(url);const id=url.split('/')[3];if(options&&id==='a')throw Error('unavailable');return {id,teamId:'delivery',state:id==='b'?'RUNNING':'STOPPED'};};
  c.load=async()=>{};
  await vm.runInContext("opsBulk('start')",c);
  assert.equal(calls.length,5);assert.match(rows[0],/Failed/);assert.match(rows[1],/Skipped/);assert.match(rows[2],/Request accepted/);
  assert.equal(vm.runInContext("ops.selected.has('c')",c),false);assert.equal(vm.runInContext('ops.busy',c),false);
});
