// Round 32: Application Monitoring page, revision details and the automatic recovery hint.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8').replace(/\r\n/g,'\n');
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const hostile='<img src=x onerror=alert(1)>';
const starter=(extra={})=>({taskId:'orders',name:'Orders',kind:'message',eventType:'kafka',state:'STARTED',live:null,lostSeconds:null,jobs:null,...extra});
const application=(extra={})=>({id:'d',application:'Shop',environment:'dev',packageId:'shop:1',teamId:'t',dataPlaneId:'p',state:'RUNNING',health:'HEALTHY',instances:1,desiredInstances:1,
  metricsEnabled:true,metricsSupported:true,canManage:true,window:'24h',since:'2026-01-01T00:00:00+00:00',starters:[starter()],workers:[],series:[],seriesTruncated:false,tasks:[],activities:[],activitiesTruncated:false,runs:[],
  totals:{jobs:0,failed:0,errorRatePercent:null,p50Ms:null,p95Ms:null,p99Ms:null,activities:0,activityTimeMs:0},...extra});

function page(answers={},dialog=null){
  const calls=[],listeners=[],panel={innerHTML:''},timers=[];
  const c=vm.createContext({state:{view:'applicationMonitoring',session:{teamId:'t',roles:['Application Manager']},deployments:[],teams:[],dataPlanes:[]},esc,calls,panelNode:panel,fmt:x=>String(x??''),status:x=>`[${esc(x)}]`,
    planeName:x=>x,teamName:x=>x,panel:(t,s,b,a='')=>`<h2>${esc(t)}</h2><p>${esc(s)}</p>${a}${b}`,metric:(v,l)=>`${l}=${v}`,setStats(){},noAction(){},toast:m=>calls.push(`TOAST ${m}`),q:key=>key==='#amPanel'||key==='#content'?panel:null,
    pageMeta:{},render(){},load:async()=>calls.push('LOAD'),controlPlaneKey:'',URLSearchParams,setInterval:run=>timers.push(run),setTimeout,clearTimeout,deskDuration:x=>`${x} s`,
    document:{addEventListener:(type,run)=>listeners.push([type,run]),querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible'},
    api:async(url,options)=>{calls.push(`${options?.method||'GET'} ${url}${options?.body?` ${options.body}`:''}`);const a=answers[url.split('?')[0]];if(a instanceof Error)throw a;return a}});
  for(const name of ['production.js','insight-hub.js','app-monitoring.js'])vm.runInContext(web(name),c);
  c.dialogs=[];c.prodDialog=async(title,body,options)=>{c.dialogs.push([title,body]);return dialog===false?null:options.onSubmit?.()};
  c.click=async(action,id='')=>{const button={dataset:{am:action,id}};for(const [type,run] of listeners)if(type==='click')run({target:{closest:x=>x==='[data-am]'?button:null}});await new Promise(r=>setTimeout(r,5))};
  c.timers=timers;return c;
}
const show=(c,x)=>{c.x=x;return vm.runInContext('amApplication(x)',c)};

test('the page is in the menu, for delivery teams with the area Applications too',()=>{
  const html=web('index.html'),admin=web('admin.js');
  assert.match(html,/<button data-view="applicationMonitoring">Application Monitoring<\/button>/);
  assert.ok(html.indexOf('/insight-hub.js')<html.indexOf('/app-monitoring.js')&&html.indexOf('/app-monitoring.js')<html.indexOf('/deep-links.js'));
  assert.ok(html.includes('/app-monitoring.css'));
  assert.match(admin,/view==='applicationMonitoring'\?'applications':view/);
  assert.match(admin,/\['applications','applicationMonitoring',/);
});

test('a slow answer is shown and the refresh leaves an open input alone',async()=>{
  const c=page();let answer,requests=0;c.api=()=>{requests++;return new Promise(done=>{answer=done})};
  c.x=application({application:'First'});vm.runInContext("am.selected='d';amLoad()",c);
  c.timers.at(-1)();c.timers.at(-1)();
  assert.equal(requests,1);
  answer(c.x);await new Promise(r=>setTimeout(r,5));
  assert.match(c.panelNode.innerHTML,/First/);
  c.timers.at(-1)();assert.equal(requests,2);
  c.document.activeElement={matches:()=>true}; // the operator starts to type while the refresh runs
  answer(application({application:'Second'}));await new Promise(r=>setTimeout(r,5));
  assert.match(c.panelNode.innerHTML,/First/);
  c.document.activeElement=null;c.timers.at(-1)();answer(application({application:'Second'}));await new Promise(r=>setTimeout(r,5));
  assert.match(c.panelNode.innerHTML,/Second/);
});

test('every value from the API is escaped',()=>{
  const c=page(),x=application({application:hostile,environment:hostile,packageId:hostile,state:hostile,health:hostile,starters:[starter({name:hostile,taskId:hostile,kind:hostile,eventType:hostile,lostSeconds:4,live:{lastJobAt:hostile,nextRunAt:hostile,inFlight:hostile}})],
    workers:[{instanceId:hostile,pid:hostile,state:hostile,startedAt:hostile,threadCount:hostile}],totals:{...application().totals,jobs:1,activities:1},
    activities:[{activityName:hostile,taskName:hostile,activityType:hostile,operation:hostile,count:1,failed:1,minMs:1,maxMs:1,averageMs:1,p95Ms:1,totalMs:1}],
    runs:[{correlationId:hostile,taskName:hostile,endedAt:hostile,failed:true,activities:1,activityTimeMs:1,elapsedMs:1}]});
  assert.ok(!show(c,x).includes('<img'));
  c.list={totals:x.totals,applications:[{...x,starters:1,startersStopped:1,reconnecting:1,jobs:x.totals}]};
  assert.ok(!vm.runInContext('amList(list)',c).includes('<img'));
});

test('a starter task shows what it does now and the matching button',()=>{
  const c=page(),html=(s,extra)=>show(c,application({starters:[starter(s)],...extra}));
  assert.match(html({}),/\[STARTED\][\s\S]*data-am="starter-stop" data-id="orders"/);
  assert.match(html({state:'STOPPED'}),/\[STOPPED\][\s\S]*data-am="starter-start" data-id="orders"/);
  assert.match(html({lostSeconds:9}),/NO CONNECTION[\s\S]*for 9 s/);
  assert.match(html({live:{paused:true}}),/intake paused/);
  assert.match(html({},{state:'STOPPED'}),/starts with the application/);
  const viewer=html({},{canManage:false});
  assert.doesNotMatch(viewer,/data-am="(starter|collect)/);
  assert.match(viewer,/needs the role Application Manager/);
});

test('stop says that the other starter tasks keep running, uses the route of the Applications page and reads the list again',async()=>{
  const c=page({'/api/deployments/d/starters/orders/stop':{state:'STOPPED'}});
  c.x=application();vm.runInContext("am.selected='d';am.data=x",c);
  await c.click('starter-stop','orders');
  assert.match(c.dialogs[0][1],/other starter tasks of <b>Shop<\/b> keep running\. Runs in progress get time to finish/);
  assert.match(c.dialogs[0][1],/older MINA version restarts its workers/);
  assert.deepEqual([...c.calls],['POST /api/deployments/d/starters/orders/stop','TOAST Orders is stopped','LOAD']);
  const cancelled=page({},false);cancelled.x=application();vm.runInContext("am.selected='d';am.data=x",cancelled);
  await cancelled.click('starter-stop','orders');
  assert.deepEqual([...cancelled.calls],[]);
});

test('execution times have the columns of the Studio, and can be switched on',async()=>{
  const c=page({'/api/deployments/d/activity-metrics':{},'/api/monitoring/applications/d':application()});
  const html=show(c,application({totals:{...application().totals,jobs:2,activities:3},activities:[{activityName:'Map',taskName:'Orders',activityType:'mapper',operation:'',count:3,failed:0,minMs:1,maxMs:5,averageMs:2.5,p95Ms:5,totalMs:7.5}]}));
  for(const title of ['Calls','Failures','Total ms','Mean ms','Min ms','Max ms','P95 ms'])assert.ok(html.includes(`<th scope="col">${title}</th>`),title);
  assert.ok(html.includes('<td>7.5</td><td>2.5</td><td>1</td><td>5</td><td>5</td>'));
  assert.match(show(c,application({metricsEnabled:false})),/data-am="collect" data-id="on"/);
  assert.doesNotMatch(show(c,application({metricsEnabled:false,metricsSupported:false})),/data-am="collect"/);
  vm.runInContext("am.selected='d'",c);await c.click('collect','on');
  assert.equal(c.calls[0],'PUT /api/deployments/d/activity-metrics {"enabled":true}');
});

test('a failed regular refresh keeps what is shown; an application that is gone returns to the list',async()=>{
  const gone=Object.assign(Error('Deployment not found'),{status:404});
  const c=page({'/api/monitoring/applications/d':gone,'/api/monitoring/applications':{totals:application().totals,applications:[]}});
  c.panelNode.innerHTML='SHOWN';vm.runInContext("am.selected='d'",c);
  await vm.runInContext('amLoad(true)',c);
  assert.equal(c.panelNode.innerHTML,'SHOWN');
  await vm.runInContext('amLoad()',c);
  assert.match(c.panelNode.innerHTML,/No application is deployed yet/);
});

test('History shows what each revision ran',()=>{
  const c=vm.createContext({}),source=web('admin.js').split('\n').find(line=>line.startsWith('function revisionStates('));
  vm.runInContext(source,c);
  c.values=[{revision:3,snapshot:{packageId:'a:2'}},{revision:2,snapshot:{state:'RUNNING',instances:2}},{revision:1,snapshot:{packageId:'a:1',environment:'dev',instances:1}}];
  assert.deepEqual({...vm.runInContext('revisionStates(values)',c)},{1:'a:1 · dev · 1 instance',2:'a:1 · dev · 2 instances',3:'a:2 · dev · 2 instances'});
});

test('a recovery policy says when it gives up',()=>{
  const c=vm.createContext({}),source=web('operations-desk.js').split('\n').find(line=>line.startsWith('function opdGivesUp('));
  vm.runInContext(source,c);
  const text=p=>{c.p=p;return vm.runInContext('opdGivesUp(p)',c)};
  assert.equal(text({maxAttempts:1,unhealthySeconds:60,backoffSeconds:60}),'gives up after about 2 minutes');
  assert.match(text({maxAttempts:10,unhealthySeconds:120,backoffSeconds:60}),/about 9 hours/);
});
