const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=name=>fs.readFileSync(path.join(path.dirname(__dirname),'web',name),'utf8').replace(/\r\n/g,'\n');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='"><img src=x onerror=alert(1)>';
const emojis='🌹 😀 ❤️ 👨‍👩‍👧 🇩🇪 👍🏽 é ß 漢字';
const bom=[0xEF,0xBB,0xBF];
const slice=(source,from,to)=>{const a=source.indexOf(from),b=source.indexOf(to,a);assert.ok(a>=0&&b>a,from);return source.slice(a,b)};
const bytes=async blob=>[...new Uint8Array(await blob.arrayBuffer())];
const answer=(body,type,name='')=>({ok:true,status:200,headers:new Headers({'content-type':type,...(name?{'content-disposition':`attachment; filename="${name}"`}:{})}),blob:async()=>new Blob([body],{type}),body:{pipeTo:async target=>target.write(body)}});

// ------------------------------------------------------------------ downloads
function downloads(response){
  const saved=[],calls=[];
  const c=vm.createContext({Blob,Uint8Array,URL:{createObjectURL:blob=>{saved.push({blob});return 'blob:x'},revokeObjectURL(){}},URLSearchParams,setTimeout(){},window:{},encodeURIComponent,
    controlPlaneKey:'scratch',state:{activeTeam:'payments'},desk:{},esc,deskId:encodeURIComponent,
    request:async(url,options)=>{calls.push({url,headers:options.headers});return response},responseErrorText:async()=>'',httpErrorText:()=>'',toast(){},
    document:{createElement:()=>({click(){saved.at(-1).name=this.download},remove(){}}),body:{append(){}}}});
  const admin=web('admin.js'),desk=web('control-desk.js');
  vm.runInContext(slice(admin,'const CSV_MARK','function toast('),c);
  vm.runInContext(slice(web('production.js'),'async function prodDownload','// ------------------------------------------------------------------- render'),c);
  vm.runInContext(slice(desk,'function deskMetricsQuery','function deskMetricsBody')+slice(desk,'async function deskExportMetrics','\n}\n')+'\n}\n',c);
  for(const start of ['async function exportProfile','async function downloadBackup'])vm.runInContext(admin.split('\n').find(line=>line.startsWith(start)),c);
  return {c,saved,calls};
}
test('a CSV download starts with the mark Excel needs and keeps every emoji',async()=>{
  const {c,saved}=downloads(answer(`name\n${emojis}\n`,'text/csv; charset=utf-8','jobs.csv'));
  await c.prodDownload('/x','fallback.csv');
  const data=await bytes(saved[0].blob);
  assert.deepEqual(data.slice(0,3),bom);assert.equal(saved[0].name,'jobs.csv');
  assert.equal(Buffer.from(data.slice(3)).toString('utf8'),`name\n${emojis}\n`);
});
test('a CSV that already has the mark does not get a second one',async()=>{
  const {c,saved}=downloads(answer('\ufeffname\n','text/csv'));await c.prodDownload('/x','a.csv');
  assert.deepEqual(await bytes(saved[0].blob),[...bom,...Buffer.from('name\n')]);
});
test('other files and an empty CSV are not damaged',async()=>{
  for(const [body,type,name] of [['{"a":1}','application/json','a.json'],['PK\u0003','application/zip','a.zip'],['line','text/plain','a.log']]){
    const {c,saved}=downloads(answer(body,type,name));await c.prodDownload('/x','x');
    assert.deepEqual(await bytes(saved[0].blob),[...Buffer.from(body)],name);
  }
  const {c,saved}=downloads(answer('','text/csv','a.csv'));await c.prodDownload('/x','x');
  assert.deepEqual(await bytes(saved[0].blob),bom);
});
test('activity timings are saved with the mark both ways a browser can save',async()=>{
  const one=downloads(answer('a,b\n','text/csv'));await one.c.deskExportMetrics('d');
  assert.deepEqual((await bytes(one.saved[0].blob)).slice(0,3),bom);
  const two=downloads(answer('a,b\n','text/csv')),written=[];
  two.c.window.showSaveFilePicker=async()=>({createWritable:async()=>({write:async x=>written.push(x),abort:async()=>{}})});
  await two.c.deskExportMetrics('d');
  assert.deepEqual([...written[0]],bom);assert.equal(written[1],'a,b\n');assert.equal(two.saved.length,0);
});
test('every download is made for the team that is selected',async()=>{
  for(const run of [c=>c.prodDownload('/x','a'),c=>c.deskExportMetrics('d'),c=>c.exportProfile('orders:1','payments','dev'),c=>c.downloadBackup('d')]){
    const {c,calls}=downloads(answer('x','text/plain'));await run(c);
    assert.equal(calls[0].headers['X-Mina-Team'],'payments');assert.equal(calls[0].headers['X-Admin-Key'],'scratch');
  }
});

// ------------------------------------------------------------------ lost connections
function workspace(){
  const c=vm.createContext({state:{session:{teamId:'technology-team',roles:[]},applications:[],deployments:[],teams:[]},desk:{section:'deployments'},deskFilter:x=>x,
    localStorage:{getItem:()=>null,setItem(){}},esc,teamName:x=>x,planeName:x=>x,status:x=>esc(x)});
  vm.runInContext(web('operations-workspace.js'),c);return c;
}
const lost=(seconds,extra={})=>({id:'a',application:'Orders',environment:'dev',state:'RUNNING',packageId:'p:1',teamId:'t',health:{status:'HEALTHY'},reconnecting:[{taskId:'t1',seconds,atLeast:false,instances:1,since:'2026-12-30T10:00:00Z'}],...extra});
test('the time without connection is written in plain words',()=>{
  const c=workspace();
  for(const [seconds,text] of [[0,'less than a minute'],[59,'less than a minute'],[60,'1 min'],[3599,'59 min'],[3600,'1 h 0 min'],[90061,'1 d 1 h'],[-5,'less than a minute'],[undefined,'less than a minute'],['x','less than a minute']])assert.equal(c.deskDuration(seconds),text);
});
test('the application card names the starter that lost its connection',()=>{
  const c=workspace();c.state.applications=[{packageId:'p:1',teamId:'t',taskInventory:[{id:'t1',name:`Inbox ${emojis}`}]}];
  c.item=lost(300);
  assert.match(vm.runInContext('opsCard(item)',c),new RegExp(`Inbox ${emojis}: no connection for 5 min`,'u'));
  c.item=lost(300);c.item.reconnecting[0].atLeast=true;c.item.reconnecting.push({taskId:'gone',seconds:1});
  const html=vm.runInContext('opsCard(item)',c);
  assert.match(html,/for at least 5 min · 1 more/);
  c.item=lost(1,{reconnecting:undefined});assert.ok(!vm.runInContext('opsCard(item)',c).includes('desk-lost'));
});
test('a starter name with HTML stays text',()=>{
  const c=workspace();c.state.applications=[{packageId:'p:1',teamId:'t',taskInventory:[{id:'t1',name:hostile}]}];c.item=lost(300);
  assert.ok(!vm.runInContext('opsCard(item)',c).includes('<img'));
});
test('a short interruption does not need attention, a minute does',()=>{
  const c=workspace();
  assert.equal(c.opsNeedsAttention(lost(30)),false);assert.equal(c.opsNeedsAttention(lost(60)),true);
  c.state.inventoryUpdatedAt=new Date(Date.now()-40000);
  assert.equal(c.opsNeedsAttention(lost(30)),true,'the time goes on while the page is open');
});
test('the inventory export starts with the mark and has the lost connections',()=>{
  const c=workspace(),source=web('operations-workspace.js');
  c.item=lost(300);
  assert.equal(vm.runInContext('opsInventoryRows([item],false)[0].noConnection',c),'t1 (5 min)');
  assert.ok(source.includes("'\\uFEFF'+opsInventoryCsv(rows)"));
});

// ------------------------------------------------------------------ channels and alert rules
function production(answers){
  const c=vm.createContext({state:{view:'production',session:{teamId:'technology-team'},deployments:[],dataPlanes:[]},pageMeta:{},render(){},esc,q:()=>null,fmt:x=>String(x??'—'),status:x=>`<span class="state">${esc(x)}</span>`,
    panel:(title,sub,body,action='')=>`${title}|${sub}|${body}|${action}`,metric:(...x)=>x.join(),setStats(){},noAction(){},URLSearchParams,setInterval(){},setTimeout(){},controlPlaneKey:'',
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[]},api:async url=>answers[url]??[]});
  vm.runInContext(web('production.js'),c);return c;
}
const channel=(extra={})=>({id:'c1',name:'Ops',type:'email',target:'smtp://mail',events:['alert'],minSeverity:'info',enabled:true,config:{smtpHost:'mail.example',toAddresses:['a@x','b@x']},delivery:{waiting:0},...extra});
test('a channel that does not answer shows how much waits and offers to try now',async()=>{
  const c=production({'/api/production/notification-channels':[channel({name:hostile,delivery:{waiting:7,waitingSince:'SINCE',nextAttemptAt:'NEXT',error:hostile}}),channel({id:'c2',delivery:{waiting:0,lastDeliveredAt:'LAST'}})],
    '/api/production/notification-deliveries?limit=50':[{id:'d1',status:'WAITING',title:emojis,channelName:'x'},{id:'d2',status:'FAILED',title:hostile,canResend:true,error:hostile},{id:'d3',status:'DELIVERED',summary:true}]});
  const html=await vm.runInContext('PROD_RENDER.channels()',c);
  assert.ok(!html.includes('<img'));
  assert.match(html,/7 waiting since SINCE · next try NEXT/);assert.match(html,/last sent LAST/);assert.match(html,/NOT REACHABLE/);
  assert.equal(html.match(/data-prod="channel-retry"/g).length,1);assert.equal(html.match(/data-prod="delivery-resend"/g).length,1);
  assert.match(html,/data-prod="delivery-resend" data-id="d2"/);assert.ok(html.includes(emojis));assert.match(html,/Sent in a summary/);
});
test('the overview tells when messages wait and says nothing otherwise',async()=>{
  const base={rollouts:{},promotions:{},alerts:{},maintenance:{},drift:0};
  const show=async extra=>vm.runInContext('PROD_RENDER.overview()',production({'/api/production/overview':{...base,...extra}}));
  assert.match(await show({notificationsWaiting:3}),/3 notification\(s\) wait/);
  assert.ok(!(await show({})).includes('wait because'));
});
test('the channel form shows the stored settings, never a secret, and escapes them',()=>{
  const c=production({});c.item=channel({name:hostile,config:{smtpHost:hostile,smtpPort:2525,toAddresses:['a@x','b@x'],passwordConfigured:true,subjectPrefix:''}});
  const html=vm.runInContext('prodChannelForm(item)',c);
  assert.ok(!html.includes('<img')&&html.includes('value="2525"')&&html.includes('a@x, b@x')&&html.includes('Leave empty to keep'));
  assert.match(html,/name="smtpPassword" type="password" value=""/);assert.match(html,/name="subjectPrefix" type="text" value=""/);
  assert.match(html,/data-prod-channel-type disabled/);
});
const form=values=>({elements:Object.fromEntries(Object.entries(values).map(([key,value])=>[key,{value:String(value),checked:value===true}])),querySelectorAll:selector=>(values[/name="(\w+)"/.exec(selector)[1]]||[]).map(value=>({value}))});
test('saving a channel without typing secrets keeps them',()=>{
  const c=production({});c.CSS={escape:x=>x};
  c.form=form({name:'Ops',url:'',signingSecret:'',minSeverity:'info',enabled:true,events:['alert']});
  const value=vm.runInContext("prodChannelPayload(form,{type:'webhook'})",c);
  assert.equal(value.url,null);assert.equal(value.signingSecret,null);assert.equal(value.enabled,true);assert.deepEqual([...value.events],['alert']);
});
test('editing a rule keeps the scope the form does not show',()=>{
  const c=production({});c.CSS={escape:x=>x};
  c.form=form({name:'R',metric:'cpu-percent',operator:'>=',threshold:80,windowSeconds:300,minEvents:1,forSeconds:0,severity:'info',dataPlaneId:'',deploymentId:'',repeatSeconds:0,escalateAfterSeconds:0,enabled:false,notifyResolved:true});
  c.rule={id:'r',name:'old',metric:'cpu-percent',teamId:'payments',environment:'qa',firing:2,createdAt:'x'};
  const value=vm.runInContext('prodRulePayload(form,rule)',c);
  assert.equal(value.teamId,'payments');assert.equal(value.environment,'qa');assert.equal(value.threshold,80);assert.equal(value.enabled,false);
  assert.ok(!('id' in value)&&!('firing' in value)&&!('createdAt' in value));
});
test('switching a rule off changes only that',async()=>{
  const sent=[],c=production({});c.toast=()=>{};c.confirm=()=>true;c.api=async(url,options)=>{if(options?.method==='PUT')sent.push([url,JSON.parse(options.body)]);return []};
  c.rule={id:'r/1',name:'R',metric:'cpu-percent',threshold:5,channelIds:['c'],enabled:true,firing:1};
  vm.runInContext('prod.cache.rules=[rule]',c);await vm.runInContext("PROD_ACTIONS['rule-switch']('r/1')",c);
  assert.deepEqual(sent,[['/api/production/alert-rules/r%2F1',{name:'R',metric:'cpu-percent',threshold:5,channelIds:['c'],enabled:false}]]);
});
test('the check before saving says how many would alert and escapes names',()=>{
  const c=production({});c.r={breaches:1,targets:30,noData:2,operator:'>=',threshold:90,unit:'%',items:[{name:hostile,value:95.123,breach:true},{name:emojis,value:null,breach:false}]};
  const html=vm.runInContext('prodRulePreview(r)',c);
  assert.ok(!html.includes('<img')&&html.includes(emojis));assert.match(html,/1 of 30 would raise an alert now · 2 without data/);assert.match(html,/No data/);assert.match(html,/first 20 of 30/);
  c.r={breaches:0,targets:0,noData:0,operator:'>=',threshold:1,items:[]};
  assert.match(vm.runInContext('prodRulePreview(r)',c),/watches nothing at the moment/);
});

// ------------------------------------------------------------------ intake controls
test('the intake table uses the starter name and shows the time without connection',()=>{
  const source=web('runtime-ops.js');
  assert.ok(!/[st]\.taskName\|\|[st]\.taskId/.test(source),'the API sends "name" for starters');
  assert.match(source,/s\.reconnecting\?/);
});
test('a double click sends an action once and the button works again afterwards',async()=>{
  let listener;const calls=[],waiting=[],c=production({});
  const source=web('production.js');c.document.addEventListener=(type,run)=>{if(type==='click')listener=run};
  vm.runInContext(slice(source,'const prodBusy',"document.addEventListener('submit'").replace('const prodBusy','var prodBusy2').replaceAll('prodBusy.','prodBusy2.'),c);
  c.record=id=>{calls.push(id);return new Promise((resolve,reject)=>waiting.push({resolve,reject}))};c.toast=()=>{};
  vm.runInContext("PROD_ACTIONS['delivery-resend']=record",c);
  const button={dataset:{prod:'delivery-resend',id:'d'},closest:selector=>selector==='[data-prod]'?button:null},event={target:button,preventDefault(){}};
  listener(event);listener(event);assert.deepEqual(calls,['d']);
  waiting[0].reject(Error('no'));await new Promise(resolve=>setImmediate(resolve));
  listener(event);assert.equal(calls.length,2);
});

// ------------------------------------------------------------------ overview
test('a status word gets a class for its colour, also with a space, and stays escaped',()=>{
  const c=vm.createContext({esc});vm.runInContext(web('admin.js').split('\n').find(line=>line.startsWith('function status(')),c);
  assert.match(c.status('NOT REACHABLE'),/class="state not-reachable">NOT REACHABLE</);assert.match(c.status('FIRING'),/state firing/);
  assert.match(c.status(hostile),/class="state unknown"/);assert.ok(!c.status(hostile).includes('<img'));assert.match(c.status(null),/state unknown/);
});
test('bad and waiting states are not drawn in the colour of a good state',()=>{
  const css=web('operations-workspace.css'),rule=color=>[...css.matchAll(new RegExp(`:is\\(([^{]*)\\)\\s*\\{\\s*color:var\\(--ops-${color}\\);border-color`,'g'))].map(match=>match[1]).join();
  for(const word of ['firing','expired','rejected','dropped','not-reachable','no-connection','failed'])assert.ok(rule('danger').split(',').includes(`.state.${word}`),word);
  for(const word of ['waiting','retrying','skipped','expiring','off','no-data'])assert.ok(rule('muted').split(',').includes(`.state.${word}`),word);
});
function home({fail=[],view='home',focused=null}={}){
  const calls=[],content={contains:()=>Boolean(focused),querySelectorAll:()=>[]};let rendered=0;
  const c=vm.createContext({state:{view,session:{teamId:'technology-team'},deployments:['old']},desk:{},esc,console,Date,document:{visibilityState:'visible',querySelector:()=>null,activeElement:focused},
    q:()=>content,api:async(url,options,retry)=>{calls.push([url,retry]);if(fail.some(x=>url.includes(x)))throw Error('no');return [url]},renderHome(){rendered++}});
  vm.runInContext(slice(web('control-desk.js'),'const DESK_HOME_SECONDS','function renderControlDeskHome'),c);
  return {c,calls,count:()=>rendered};
}
test('the overview refreshes by itself and keeps the last values when an answer fails',async()=>{
  const page=home({fail:['/api/deployments']});await page.c.deskRefreshHome();
  assert.equal(page.c.state.deployments[0],'old');assert.equal(page.c.state.homeStale,true);assert.equal(page.count(),1);
  assert.ok(page.calls.every(([,retry])=>retry===false),'a refresh in the background never opens the sign-in window');
  const good=home();await good.c.deskRefreshHome();
  assert.equal(good.c.state.homeStale,false);assert.equal(good.c.state.deployments[0],'/api/deployments');
});
test('the overview does not refresh another page and a delivery team asks only for what it may see',async()=>{
  const other=home({view:'teams'});await other.c.deskRefreshHome();assert.equal(other.calls.length,0);
  const team=home();team.c.state.session={teamId:'payments'};await team.c.deskRefreshHome();
  assert.deepEqual(team.calls.map(([url])=>url),['/api/deployments']);
});
test('a page opened while the overview refreshes is not written over',async()=>{
  const page=home(),done=page.c.deskRefreshHome();page.c.state.view='teams';await done;assert.equal(page.count(),0);
});

// ------------------------------------------------------------------ sign-in in several tabs
function signIn({stored,entered=null}){
  const source=web('admin.js'),storage={key:stored},calls=[];let asked=0,loads=0;
  const c=vm.createContext({state:{},setTimeout:run=>run(),load(){loads++},askControlPlaneCredential:async()=>{asked++;return entered},httpErrorText:()=>'no',apiErrorText:()=>'no',responseErrorText:async()=>'no',
    localStorage:{getItem:()=>storage.key??null,setItem:(name,value)=>{storage.key=value},removeItem:()=>{delete storage.key}},
    request:async(url,options)=>{calls.push(options.headers['X-Admin-Key']);const ok=options.headers['X-Admin-Key']==='new';return {status:ok?200:401,ok,headers:new Headers({'content-type':'application/json'}),json:async()=>({ok}),text:async()=>'{}'}}});
  vm.runInContext("let controlPlaneKey='old';"+slice(source,'function newerSignIn','async function api(url')+source.split('\n').find(line=>line.startsWith('async function api(url')),c);
  return {c,storage,calls,asked:()=>asked,loads:()=>loads};
}
test('a tab goes on with the sign-in of another tab instead of asking again',async()=>{
  const page=signIn({stored:'new'});await page.c.api('/api/x');
  assert.equal(page.asked(),0);assert.deepEqual(page.calls,['old','new']);assert.equal(page.loads(),1,'the page shows who is signed in now');
});
test('an action is not sent under a sign-in the page has not shown',async()=>{
  const page=signIn({stored:'new'});await assert.rejects(page.c.api('/api/x',{method:'POST'}));
  assert.equal(page.asked(),1);assert.deepEqual(page.calls,['old']);
});
test('cancelling the sign-in removes only the credential that was refused',async()=>{
  const other=signIn({stored:'new'});await assert.rejects(other.c.api('/api/x',{method:'POST'}));assert.equal(other.storage.key,'new');
  const same=signIn({stored:'old'});await assert.rejects(same.c.api('/api/x'));assert.equal(same.storage.key,undefined);assert.equal(same.asked(),1);
});

// ------------------------------------------------------------------ many deployments
function runtimePage(tab,values){
  const source=web('runtime-ops.js'),c=vm.createContext({esc,values,api:async()=>c.values,state:{session:{teamId:'technology-team'}},status:x=>esc(x),fmt:x=>esc(x),deskDuration:x=>`${x} s`,
    panel:(title,sub,body)=>`<section>${esc(title)}${body}</section>`,field:(label,body)=>body,input:(name,value,type,extra)=>`<input name="${name}" value="${esc(value)}" ${extra}>`,checkbox:(name,label,on)=>`<input type="checkbox" name="${name}" ${on?'checked':''}>`});
  vm.runInContext(slice(source,'const rops=','async function ropsDeployments')+slice(source,'// A page with thousands','function renderRuntimeOps')+'var ROPS_RENDER={'+slice(source,'  async intake(){','  async stores(){')+'};',c);
  const page={c,html:()=>vm.runInContext(`ROPS_RENDER.${tab}()`,c),find:(name,value)=>vm.runInContext(`rops.find.${tab}.${name}=${JSON.stringify(value)}`,c),panels:html=>html.split('<section>').length-1};
  return page;
}
const intakeRow=(index,extra={},starter={})=>({deploymentId:`d${index}`,application:`App ${index}`,environment:'dev',dataPlaneId:'plane-1',supported:true,applied:true,revision:1,agentLastSeenSeconds:5,starters:[{taskId:'t',name:`Orders ${index}`,kind:'message',effective:{},status:{},...starter}],...extra});
const timerRow=(index,timer={})=>({deploymentId:`d${index}`,application:`App ${index}`,environment:'dev',dataPlaneId:'plane-1',supported:true,blackouts:[],timers:[{taskId:'t',name:`Night ${index}`,kind:'timer',...timer}]});
for(const [tab,row] of [['intake',intakeRow],['schedules',timerRow]]){
  test(`${tab}: thousands of deployments are shown 25 at a time and none is hidden silently`,async()=>{
    const page=runtimePage(tab,Array.from({length:3000},(_,index)=>row(index)));let html=await page.html();
    assert.equal(page.panels(html),25);assert.match(html,/3000 deployments/);assert.match(html,/Showing 25 of 3000/);assert.match(html,/data-rops="find-more" data-id="\w+"[^>]*>Show 25 more/);
    page.find('shown',2990);html=await page.html();assert.equal(page.panels(html),2990);assert.match(html,/Show 10 more/);
    page.find('shown',3015);html=await page.html();assert.equal(page.panels(html),3000);assert.ok(!html.includes('find-more'));
  });
  test(`${tab}: the search finds application, starter and emojis in any case`,async()=>{
    const values=Array.from({length:60},(_,index)=>row(index));values[50].application=`Größe ${emojis}`;
    const page=runtimePage(tab,values);
    for(const q of ['🌹','GRÖSSE'.replace('SS','ß'),'👨‍👩‍👧 dev','漢字 plane-1',tab==='intake'?'orders 50':'NIGHT 50']){page.find('q',q);const html=await page.html();assert.equal(page.panels(html),1,q);assert.match(html,/1 of 60 deployments/)}
    page.find('q','nothing like this');const html=await page.html();assert.equal(page.panels(html),0);assert.match(html,/Nothing matches/);assert.match(html,/name="q"/);
  });
  test(`${tab}: a search text with HTML stays text`,async()=>{
    const page=runtimePage(tab,[row(1),row(2)]);page.find('q',hostile);assert.ok(!(await page.html()).includes('<img'));
  });
  test(`${tab}: one deployment needs no search`,async()=>{
    const page=runtimePage(tab,[row(1)]);assert.ok(!(await page.html()).includes('<form'));
  });
}
test('intake: "needs attention" keeps what is paused, without connection, open or not confirmed',async()=>{
  const page=runtimePage('intake',[intakeRow(0),intakeRow(1,{applied:false}),intakeRow(2,{},{effective:{paused:true}}),intakeRow(3,{},{reconnecting:{seconds:90}}),intakeRow(4,{},{status:{breaker:'OPEN'}}),intakeRow(5,{},{status:{breaker:'CLOSED'}}),intakeRow(6,{applied:false,supported:false})]);
  page.find('problems',true);const html=await page.html();
  assert.deepEqual([...html.matchAll(/<section>App (\d)/g)].map(x=>x[1]),['1','2','3','4']);assert.match(html,/4 of 7 deployments/);
});
test('schedules: "needs attention" keeps paused timers and stopped starters',async()=>{
  const page=runtimePage('schedules',[timerRow(0),timerRow(1,{effectivePaused:true}),timerRow(2,{starterStopped:true})]);
  page.find('problems',true);assert.deepEqual([...(await page.html()).matchAll(/<section>App (\d)/g)].map(x=>x[1]),['1','2']);
});

// ------------------------------------------------------------------ secrets for the next version
function configForm(text,{environment='dev',refuse=false}={}){
  const calls=[],toasts=[],box={value:text,dataset:{known:'["DB_PASSWORD"]',environment:'dev'}};
  const fields={'#deskConfigSecrets':box,'#deskConfigEnvironment':{value:environment},'#deskConfigInstances':{value:'1'},'#deskConfigHealth':{checked:true}};
  const c=vm.createContext({desk:{selected:'d1'},deskId:encodeURIComponent,document:{querySelectorAll:()=>[]},q:selector=>fields[selector],toast:(message,bad)=>toasts.push([message,bad]),load:async()=>{},
    api:async(url,options)=>{if(refuse&&url.endsWith('/secrets'))throw Error('Unknown secret keys: X');calls.push([url.split('/').at(-1),JSON.parse(options.body)]);return {}}});
  vm.runInContext(slice(web('control-desk.js'),'async function deskSaveConfig','async function deskStarter'),c);
  return {c,calls,toasts};
}
test('a secret of a newer version is stored first and the running version gets only its own',async()=>{
  const form=configForm(`{"DB_PASSWORD":"a","NEW_TOKEN":"${emojis}"}`);await form.c.deskSaveConfig('save');
  assert.deepEqual(form.calls.map(call=>call[0]),['secrets','configuration']);
  assert.deepEqual(form.calls[0][1],{values:{NEW_TOKEN:emojis}});assert.deepEqual(form.calls[1][1].secrets,{DB_PASSWORD:'a'});
});
test('normal secrets, an upgrade and a move to another environment work as before',async()=>{
  const plain=configForm('{"DB_PASSWORD":"a"}');await plain.c.deskSaveConfig('redeploy');assert.deepEqual(plain.calls.map(call=>call[0]),['configuration']);
  const moved=configForm('{"OTHER":"a"}',{environment:'test'});await moved.c.deskSaveConfig('redeploy');assert.deepEqual(moved.calls.map(call=>call[0]),['configuration']);assert.deepEqual(moved.calls[0][1].secrets,{OTHER:'a'});
  const rolling=configForm('{"NEW":"a"}');await rolling.c.deskSaveConfig('rolling');assert.deepEqual(rolling.calls.map(call=>call[0]),['configuration']);assert.deepEqual(rolling.calls[0][1].secrets,{NEW:'a'});
});
test('an unknown secret name is reported and nothing else is saved',async()=>{
  const form=configForm('{"X":"a"}',{refuse:true});await form.c.deskSaveConfig('save');assert.deepEqual(form.calls,[]);assert.deepEqual(form.toasts,[['Unknown secret keys: X',true]]);
});
test('the form lists what is stored for another version as not used',()=>{
  const line=web('control-desk.js').split('\n').find(x=>x.includes('id="deskConfigSecrets"'));
  const c=vm.createContext({esc,status:esc,choices:['dev'],item:{environment:'dev',secrets:[{name:'DB_PASSWORD',configured:true}],secretsForOtherVersions:[hostile]}});
  vm.runInContext(`var body;${line}`,c);assert.match(c.body,/STORED FOR ANOTHER VERSION, NOT USED NOW/);assert.ok(!c.body.includes('<img'));
  c.item={environment:'dev',secrets:[]};vm.runInContext(line,c);assert.ok(!c.body.includes('STORED FOR ANOTHER'));
});
