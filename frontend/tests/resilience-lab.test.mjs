import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';

function load(name) {
  const source = readFileSync(new URL('../src/'+name+'.ts',import.meta.url),'utf8');
  const {outputText} = ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}});
  const result = {};
  new Function('exports','require',outputText)(result, path=>load(path.slice(2)));
  return result;
}
const {candidates, retrySettings, scenarios, faultProfiles, fitsRequest, plannedRetries} = load('resilienceScenarios');
const send = {task:'Main',activity:'Send'};
const ack = {task:'Main',activity:'Confirm'};
const base = {task:'Main',mocks:[{...send,output:{ok:true}}],verifyOrder:[send,ack],
  verify:[{...send,times:1},{...ack,times:1}],assertions:[{...send,on:'output',path:'/ok',equals:true}]};
const [choice] = candidates([base]);

test('Lab ignores skipped and multi-call mocks',()=>{
  for (const times of [0,2]) assert.deepEqual(candidates([{...base,verify:[{...send,times}]}]),[]);
  assert.equal(choice.activity,'Send');
});

test('Lab simulates selective retries and preserves assertions and call order',()=>{
  const settings = retrySettings({type:'http', config:{advanced:{retryCount:'${properties.count}',retryFaultTypes:'503 TimeoutError'}}},
    {'advanced.retryEnabled':true,count:2});
  assert.equal(settings.unknown,false);
  const {cases} = scenarios(choice,{task:'Main',activity:'Fallback'},ack,5,faultProfiles,true,true,settings);
  assert.equal(cases.length,12);
  const last = cases.find(c=>c.name==='503 · Recover on call 3');
  assert.equal(last.assertions[0].attempt,3);
  assert.deepEqual(last.verifyOrder.map(row=>row.attempt),[1,2,3,undefined]);
  assert.equal(last.simulateRetryDelays,true);
  assert.deepEqual(last.verify[0],{...ack,times:1});
  assert.equal(base.assertions[0].attempt,undefined);
  const denied = cases.find(c=>c.name.startsWith('403'));
  assert.deepEqual(denied.verify.map(row=>row.times),[1,1,0]);
});

test('Lab honors disabled retries, policy precedence and unknown budgets',()=>{
  const off = retrySettings({type:'http',config:{advanced:{retryEnabled:false}}},{'advanced.retryEnabled':true});
  assert.equal(scenarios(choice,undefined,undefined,1,faultProfiles,false,false,off).cases.length,8);
  const policy = retrySettings({type:'http',config:{errorPolicy:{action:'retry',retryCount:4}}},{});
  assert.equal(policy.count,4);
  assert.equal(retrySettings({type:'http',config:{advanced:{retryEnabled:true,retryMaxElapsedSeconds:5}}},{}).unknown,true);
});

test('A parent can catch and rethrow without confirming a nested send',()=>{
  const settings = retrySettings({type:'http',config:{advanced:{retryEnabled:true,retryCount:1}}},{});
  const handler = {task:'Router',activity:'Catch'};
  const skipped = {task:'Router',activity:'Send'};
  const outage = scenarios({...choice,base:{...base,task:'Router'}},handler,skipped,1,
    [faultProfiles[0]],false,true,settings,false).cases.at(-1);
  assert.equal(outage.expectedStatus,'failed');
  assert.deepEqual(outage.verifyOrder,[{...send,attempt:1},{...send,attempt:2},{...handler,attempt:1}]);
  assert.deepEqual(outage.verify,[{...send,times:2},{...handler,times:1},{...skipped,times:0}]);
});

test('Graceful completion supports exact false, null and object results without a separate handler',()=>{
  const settings = retrySettings({type:'http',config:{errorPolicy:{action:'continue'}}},{});
  for (const result of [false,null,{accepted:false}]) {
    const outage = scenarios(choice,undefined,undefined,1,[faultProfiles[0]],false,true,settings,true,result).cases.at(-1);
    assert.equal(outage.expectedStatus,'completed');
    assert.deepEqual(outage.expected,result);
  }
});

test('Do not inject additional failures into a baseline with a fault sequence',()=>{
  const sequence = [{fault:{message:'busy'}},{output:{ok:true}}];
  assert.equal(candidates([{...base,mocks:[...base.mocks,{...ack,sequence}]}]).length,0);
  assert.equal(candidates([{...base,mocks:[...base.mocks,{...ack,sequence:sequence.slice(1)}]}]).length,1);
});

test('Dynamic budgets retain fault exclusions and correctly resolve false circuit flags',()=>{
  const advanced = {retryEnabled:true,retryCount:'',retryFaultTypes:'503',circuitEnabled:'false'};
  const task = {type:'kafka',config:{operation:'publish',advanced}};
  const settings = retrySettings(task,{});
  assert.equal(settings.unknown,false);
  assert.equal(settings.count,3);
  advanced.retryMaxElapsedSeconds = 12;
  const limited = retrySettings(task,{});
  assert.equal(limited.unknown,true);
  assert.deepEqual(faultProfiles.map(profile=>plannedRetries(profile,{...limited,count:1})),[0,0,0,0,1,0,0]);
});

test('Size guard accounts for unicode escaping and repetition in the request',()=>{
  const item = {value:'🌙'.repeat(45000)};
  assert.ok(fitsRequest([item]));
  assert.equal(fitsRequest([item,item]),false);
});
