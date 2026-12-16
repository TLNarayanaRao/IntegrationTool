import type {JsonObject} from './MypyUnitValueEditor';
import type {TestTask} from './MypyUnitSuiteEditor';
import {supportsActivityCircuit, supportsOutboundRetry} from './activityResilience';

export type Target = {task: string; activity: string};
type Candidate = Target & {base: JsonObject; label: string; output: unknown};
const same = (row: JsonObject, target: Target) => row.task === target.task && row.activity === target.activity;
const rows = (value: unknown): JsonObject[] => Array.isArray(value) ? value : [];
const object = (value: unknown): JsonObject => value && typeof value === 'object' ? value as JsonObject : {};

export const faultProfiles = [
  {label: 'Connection lost', type: 'ConnectionError', code: 'UNAVAILABLE'},
  {label: 'Request timed out', type: 'TimeoutError', code: 'TIMEOUT'},
  {label: 'Rate limited', type: 'HttpError', code: '429'},
  {label: 'Bad gateway', type: 'HttpError', code: '502'},
  {label: 'Service unavailable', type: 'HttpError', code: '503'},
  {label: 'Gateway timeout', type: 'HttpError', code: '504'},
  {label: 'Access denied', type: 'HttpError', code: '403'},
];
type Profile = typeof faultProfiles[number];

// The Studio endpoint measures Python's ASCII JSON with spaces after separators.
// Stop on the first oversized case instead of serializing the whole matrix.
export function fitsRequest(cases: JsonObject[]) {
  let remaining = 1024 * 1024 - 4096; // environment, mode and case selection
  for (const row of cases) {
    const json = JSON.stringify(row);
    remaining -= json.length + 2;
    if (remaining < 0) return false;
    let quoted = false;
    for (let i=0; i<json.length; i++) {
      const c = json[i];
      if (c === '\\') i++;
      else if (c === '"') quoted = !quoted;
      else if (!quoted && (c === ',' || c === ':')) remaining--;
      else if (json.charCodeAt(i) >= 127) remaining -= 5;
    }
    if (remaining < 0) return false;
  }
  return true;
}

export function candidates(cases: JsonObject[]) {
  const choices: Candidate[] = [];
  cases.forEach((base, index) => {
    if ((base.expectedStatus ?? 'completed') !== 'completed' ||
        rows(base.mocks).some(mock => 'fault' in mock || rows(mock.sequence).some(step=>'fault' in step))) return;
    for (const mock of rows(base.mocks)) {
      if (!('output' in mock) || typeof mock.task !== 'string' || typeof mock.activity !== 'string') continue;
      const target = {task:mock.task, activity:mock.activity};
      if (rows(base.verify).some(row => same(row,target) && row.times !== 1) ||
          [...rows(base.assertions), ...rows(base.verifyOrder)].some(row=>same(row,target) && Number(row.attempt)>1)) continue;
      choices.push({...target,base,output:mock.output,
        label: (index+1)+'. '+(base.name || base.task)+' · '+mock.task+' / '+mock.activity});
    }
  });
  return choices;
}

export function retrySettings(activity: TestTask['activities'][number] | undefined, properties: JsonObject) {
  const config = activity?.config || {};
  const policy = object(config.errorPolicy);
  const explicit = policy.action === 'retry';
  const settings = explicit ? policy : object(config.advanced);
  const read = (name: string, fallback: unknown) => {
    const inherited = !explicit && (name !== 'retryEnabled' || activity?.type !== 'basic');
    const raw = settings[name] ?? (inherited ? properties['advanced.'+name] : undefined) ?? fallback;
    const ref = typeof raw === 'string' && /^\$\{properties\.(.+)\}$/.exec(raw);
    return ref ? properties[ref[1]] : raw;
  };
  const outbound = supportsOutboundRetry(activity?.type, String(config.operation || ''));
  const enabled = explicit ? 'true' : outbound ? String(read('retryEnabled',false)).toLowerCase().trim() : 'false';
  const on = ['true','1','yes','on'].includes(enabled);
  const countValue = read('retryCount',explicit ? 0 : 3);
  const count = on ? Number(countValue === '' ? (explicit ? 0 : 3) : countValue) : 0;
  const raw = read('retryFaultTypes','');
  const faults = String(raw ?? '').split(/[,\s]+/).filter(Boolean);
  const unknownFilter = raw === undefined || faults.some(f=>f.includes('$'));
  const circuit = supportsActivityCircuit(activity?.type,String(config.operation || '')) &&
    !['false','0','no','off',''].includes(String(object(config.advanced).circuitEnabled ?? false).trim().toLowerCase());
  const unknown = (!['false','0','no','off',''].includes(enabled) && !on) || !Number.isInteger(count) ||
    count<0 || count>100 || on && (unknownFilter || Number(read('retryMaxElapsedSeconds',0)) !== 0 || circuit);
  return {count, faults:unknownFilter ? [] : faults, unknown, explicit, unknownFilter};
}

export function plannedRetries(profile: Profile, settings: ReturnType<typeof retrySettings>) {
  return !settings.faults.length || settings.faults.some(f=>[profile.code,profile.type,'MinaFault'].includes(f))
    ? settings.count : 0;
}

export function scenarios(choice: Candidate, fallback: Target | undefined, skip: Target | undefined, failures: number,
  profiles: Profile[], sweep: boolean, simulate: boolean, settings: ReturnType<typeof retrySettings>,
  completed = !!fallback, expected?: unknown) {
  const {base, task, activity, output} = choice;
  const target = {task, activity};
  const mocks = (behavior: JsonObject) => rows(base.mocks).map(mock => same(mock,target) ? {...target,...behavior} : mock);
  const verify = (times: number) => [...rows(base.verify).filter(row=>!same(row,target)), {...target,times}];
  const fixture = {task:base.task,input:base.input,inputFormat:base.inputFormat,validateInput:base.validateInput,
    timeoutSeconds:base.timeoutSeconds,traceInvocations:true,simulateRetryDelays:simulate};
  const cases: JsonObject[] = [{...base,...fixture,name:'Healthy dependency',verify:verify(1)}];
  for (const profile of profiles) {
    const retries = plannedRetries(profile,settings);
    const prefix = profiles.length>1 ? profile.code+' · ' : '';
    const fault = {fault:{type:profile.type,code:profile.code,message:'Simulated fault · '+profile.label}};
    const checks = (count:number) => Array.from({length:count},(_,i)=>({...target,on:'fault',attempt:i+1,path:'/code',equals:profile.code}));
    const calls = (count:number) => Array.from({length:count},(_,i)=>({...target,attempt:i+1}));
    const limit = Math.min(failures,retries);
    for (let n=sweep ? 1 : limit; n>0 && n<=limit; n++) {
      const assertions = rows(base.assertions).map(a=>same(a,target) && a.on==='output' ? {...a,attempt:n+1} : a);
      const order = rows(base.verifyOrder);
      const verifyOrder = order.some(a=>same(a,target)) ? order.flatMap(a=>same(a,target) ? calls(n+1) : [a]) : order;
      cases.push({...base,...fixture,name:prefix+'Recover on call '+(n+1), verify:verify(n+1), verifyOrder,
        mocks:mocks({sequence:[...Array(n).fill(fault),{output}]}),
        assertions:[...assertions,...checks(n),{...target,on:'output',attempt:n+1,path:'',equals:output}]});
    }
    const attempts = retries+1;
    const order = calls(attempts);
    const counts = [{...target,times:attempts}];
    if (fallback) {
      order.push({...fallback,attempt:1});
      counts.push({...fallback,times:1});
    }
    if (skip) counts.push({...skip,times:0});
    cases.push({...fixture,name:prefix+(retries ? 'Sustained outage' : 'Fail without retry'),mocks:mocks(fault),
      expectedStatus:completed?'completed':'failed',...(completed && expected!==undefined ? {expected} : {}),
      assertions:checks(attempts),verify:counts,verifyOrder:order.length>1?order:[]});
  }
  return {cases};
}
