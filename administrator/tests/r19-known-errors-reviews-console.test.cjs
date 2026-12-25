const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const web=name=>fs.readFileSync(__dirname+'/../web/'+name,'utf8');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const h='<img src=x onerror=alert(1)>';
const known={id:'k"><script>',title:h,messageContains:h,faultType:h,application:h,cause:h,fix:h,replay:'safe',link:'javascript:alert(1)',teamId:h,shared:false,canEdit:true,createdBy:h,createdAt:h};
const review={id:'r1',name:h,startedAt:h,startedBy:h,dueAt:h,completedAt:null,total:2,kept:0,removed:1,waiting:1,overdue:true,items:[
  {id:'team-token:1',kind:'team-token',name:h,teamId:h,access:[h],lastUsedAt:h,idleDays:91.5,unused:true},
  {id:'directory-group:1',kind:'directory-group',name:h,teamId:h,access:[h],decision:'remove',result:h,decidedBy:h,decidedAt:h,note:h}]};
const responses={
  '/api/operations/failures':{openJobs:3,kinds:2,explained:1,groups:[{id:'g',message:h,faultType:h,example:h,count:2,applications:[h],firstAt:h,lastAt:h,known:null},{id:'g2',message:h,faultType:h,count:1,applications:[h],firstAt:h,lastAt:h,known}]},
  '/api/operations/known-errors':[known],
  '/api/operations/announcements':[{id:'a"><script>',text:h,severity:'warning',startsAt:h,endsAt:h,teamIds:[h],createdBy:h,state:'SHOWING'}],
  '/api/operations/access-reviews':{reviews:[review],lastCompletedAt:null,accessCount:2},
  '/api/operations/access-reviews/r1':review,
};
function context(session={teamId:'technology-team',roles:['Owner']}){
  const c=vm.createContext({state:{view:'operationsDesk',session,deployments:[],teams:[]},esc,fmt:x=>String(x??''),location:{origin:'https://cp.test'},visited:[],
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:()=>'',setStats(){},noAction(){},toast(){},q:()=>null,pageMeta:{},render(){},confirm:()=>true,load:async()=>'loaded',
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,clearTimeout,CSS:{escape:x=>x},localStorage:{getItem:()=>'["hidden"]',setItem(){}},rops:{jobs:{q:'',offset:50,status:''}},
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async url=>{const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  c.deskNavigate=view=>c.visited.push(view);
  for(const name of ['production.js','reliability.js','operations-desk.js','operations-knowledge.js'])vm.runInContext(web(name),c);
  return c;
}

test('new tabs, forms and the banner escape hostile values',async()=>{
  const c=context();
  for(const tab of ['errors','announcements','reviews']){
    const html=await vm.runInContext(`OPD_RENDER.${tab}()`,c);
    assert.ok(!html.includes('<img')&&!html.includes('<script'),tab);assert.ok(html.includes('&lt;img'),tab);assert.ok(!html.includes('href="javascript'),tab);
  }
  for(const html of [vm.runInContext('opkKnownForm',c)(known),vm.runInContext('opkBanner',c)([{id:h,text:h,severity:'critical'}],[])]){assert.ok(!html.includes('<img'));assert.ok(html.includes('&lt;img'))}
});

test('technology-only tabs are hidden and viewers get no change buttons',async()=>{
  const viewer=context({teamId:'orders',teamKind:'delivery',roles:['Application Viewer']});
  const tabs=[...vm.runInContext('opdTabs().map(x=>x[0])',viewer)];
  assert.ok(tabs.includes('errors')&&!tabs.includes('announcements')&&!tabs.includes('reviews'));
  const html=await vm.runInContext('OPD_RENDER.errors()',viewer);
  for(const action of ['known-new','known-from','failure-replay','failure-close'])assert.ok(!html.includes(`data-opd="${action}"`),action);
});

test('all jobs of one failure are replayed or closed with what the page showed',async()=>{
  const c=context(),sent=[],messages=[];
  c.toast=message=>messages.push(message);c.opdLoadStub=async()=>{};vm.runInContext('opdLoad=opdLoadStub',c);
  c.dialog=async(title,body,options)=>{assert.ok(!body.includes('<img'));return options.onSubmit({})};
  c.json=async(url,body)=>{sent.push([url,{...body}]);return {jobs:3,done:1,remaining:2,skipped:[{application:'Orders (dev)',reason:'Offline'}]}};
  vm.runInContext("prodDialog=dialog;prodJson=json;formValue=(form,name)=>name==='outcome'?'discard':'Fixed'",c);
  vm.runInContext(`opd.cache.failures={groups:[{id:'g/1',message:'<img src=x>',applications:['Orders'],count:3,lastAt:'T1'}]}`,c);
  await vm.runInContext("OPD_ACTIONS['failure-replay'](0)",c);await vm.runInContext("OPD_ACTIONS['failure-close'](0)",c);
  assert.deepEqual(sent,[['/api/operations/failures/g%2F1/replay',{reason:'Fixed',seenUntil:'T1'}],['/api/operations/failures/g%2F1/discard',{reason:'Fixed',seenUntil:'T1'}]]);
  assert.equal(messages[0],'1 of 3 job(s) done, 2 still open. Orders (dev): Offline');
  const html=await vm.runInContext('OPD_RENDER.errors()',context());
  assert.equal((html.match(/data-opd="failure-replay"/g)||[]).length,2);
});

test('a review can only be finished when every item has a decision',async()=>{
  const html=await vm.runInContext('OPD_RENDER.reviews()',context());
  assert.match(html,/data-opd="review-complete"[^>]*disabled/);
  assert.equal((html.match(/data-opd="review-remove"/g)||[]).length,1,'a removed item offers no action');
});

test('hidden announcements stay hidden, critical ones always show',()=>{
  const banner=vm.runInContext('opkBanner',context());
  assert.equal(banner([{id:'hidden',text:'x',severity:'info'}]),'');
  const html=banner([{id:'hidden',text:'x',severity:'critical'}]);
  assert.match(html,/role="alert"/);assert.ok(!html.includes('announce-hide'));
});

test('matching text leaves out the changing parts, and Show jobs opens the filtered list',()=>{
  const c=context();
  assert.equal(vm.runInContext("opkStablePart('Connection to … refused for order …')",c),'refused for order');
  vm.runInContext("opd.cache.failures={groups:[{message:'Order … was refused'}]};OPD_ACTIONS['failure-jobs'](0)",c);
  assert.deepEqual([c.rops.jobs.q,c.rops.jobs.status,c.rops.jobs.offset,...c.visited],['was refused','OPEN',0,'runtimeOps']);
  assert.ok(web('runtime-ops.js').includes(`['${c.rops.tab}'`),'the tab exists');
});

test('the script loads after the page it extends',()=>{
  const html=web('index.html');
  assert.ok(html.indexOf('/operations-knowledge.js')>html.indexOf('/operations-desk.js'));
  assert.ok(web('runtime-ops.js').includes('opkKnown(j.knownError)'));
});

test('the banner also appears for the load that began before this script',async()=>{
  const c=context(null);let wait;c.setTimeout=fn=>{wait=fn};let asked=0;c.api=async()=>{asked++;return []};
  vm.runInContext('opkFirstBanner()',c);assert.equal(asked,0);
  c.state.session={teamId:'technology-team'};wait();assert.equal(asked,1);
});
