// "Failed to fetch" never reaches an operator: the console explains it and reconnects by itself.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const web=path.join(path.dirname(__dirname),'web');
const read=name=>fs.readFileSync(path.join(web,name),'utf8').replace(/\r\n/g,'\n');

function console_({answer,online=true,dialog=false}){
  const source=read('admin.js'),start=source.indexOf('// A browser only says'),end=source.indexOf('// Client-side "show more"');
  assert.ok(start>0&&end>start);
  const pill={textContent:'ONLINE',offline:false,classList:{add(){pill.offline=true},remove(){pill.offline=false}}},timers=[],toasts=[],seen=[];
  let loads=0;
  const c=vm.createContext({controlPlaneKey:'',state:{},q:key=>key==='#health'?pill:null,toast:text=>toasts.push(text),load(){loads++},Error,JSON,
    navigator:{onLine:online},location:{host:'cp.example:8443'},setTimeout:run=>{timers.push(run);return timers.length},
    document:{querySelector:()=>dialog?{}:null},fetch:async(url,options)=>{seen.push(url);return answer(url,options)}});
  vm.runInContext(source.slice(start,end),c);
  return {c,pill,timers,toasts,seen,loads:()=>loads};
}
const down=()=>{throw new TypeError('Failed to fetch')};
const reply=(status,body,statusText='')=>({ok:status<400,status,statusText,json:async()=>{if(body===undefined)throw new SyntaxError('Unexpected token <');return body}});

test('a server that does not answer is explained, for reading and for changing',async()=>{
  const {c,pill}=console_({answer:down});
  await assert.rejects(c.api('/api/x'),error=>{
    assert.match(error.message,/^The Control Plane at cp\.example:8443 is not answering\..*reconnects by itself\.$/);
    assert.doesNotMatch(error.message,/fetch/i);assert.equal(error.unreachable,true);return true});
  assert.deepEqual([pill.textContent,pill.offline],['NOT CONNECTED',true]);
  await assert.rejects(c.api('/api/x',{method:'POST'}),/may already have been carried out: check that before you repeat it/);
  await assert.rejects(console_({answer:down,online:false}).c.api('/api/x'),/^Error: This computer has no network connection\./);
});
test('the page continues when the server is back, with one retry at a time',async()=>{
  let up=false;const page=console_({answer:()=>up?reply(200,{ok:true}):down()});
  for(let i=0;i<3;i++)await assert.rejects(page.c.api('/api/x'));
  assert.equal(page.timers.length,1);
  await page.timers[0]();assert.equal(page.timers.length,2);assert.equal(page.loads(),0);
  up=true;await page.timers[1]();
  assert.equal(page.loads(),1);assert.equal(page.timers.length,2);
  assert.deepEqual(page.toasts,['Connected to the Control Plane again']);assert.equal(page.pill.offline,false);
  assert.equal(page.seen.at(-1),'/api/health');
});
test('an open form is not thrown away on reconnect',async()=>{
  let up=false;const page=console_({dialog:true,answer:()=>up?reply(200,{}):down()});
  await assert.rejects(page.c.api('/api/x'));up=true;await page.timers[0]();
  assert.equal(page.loads(),0);assert.equal(page.toasts.length,1);
});
test('a cancelled request stays cancelled and does not mark the server as lost',async()=>{
  const page=console_({answer:()=>{throw Object.assign(Error('stopped'),{name:'AbortError'})}});
  await assert.rejects(page.c.api('/api/x'),{name:'AbortError'});
  assert.equal(page.timers.length,0);assert.equal(page.pill.textContent,'ONLINE');
});
test('answers without a reason are explained and reasons are kept',async()=>{
  const message=async(...args)=>{try{await console_({answer:()=>reply(...args)}).c.api('/api/x',{},false)}catch(error){return error.message}};
  assert.match(await message(502,undefined,'Bad Gateway'),/not available behind its gateway \(HTTP 502 Bad Gateway\)/);
  assert.match(await message(500,undefined),/internal error \(HTTP 500\)\. Its log/);
  assert.equal(await message(409,{detail:'Name is taken'}),'Name is taken');
  assert.equal(await message(503,{detail:'Paused for backup'}),'Paused for backup');
  assert.equal(await message(404,undefined,'Not Found'),'Not Found');
  assert.match(await message(200,undefined),/incomplete or not JSON/);
});
test('no console file sends a request around the explanation',()=>{
  for(const name of fs.readdirSync(web).filter(file=>file.endsWith('.js'))){
    const calls=[...read(name).matchAll(/\bfetch\(([^,)]*)/g)].map(match=>match[1]);
    // The sign-in list and sign-out ignore a failure; the other two are the explanation itself.
    assert.deepEqual(calls.filter(call=>!["'/api/auth/realms'","'/api/auth/logout'","'/api/health'",'url'].includes(call)),[],name);
    if(name!=='admin.js')assert.deepEqual(calls,[],name);
  }
});
