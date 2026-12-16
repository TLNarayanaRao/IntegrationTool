import {useState} from 'react';
import {Activity, ArrowRight, CircleCheck, CircleX, FlaskConical} from 'lucide-react';
import {isObject, type JsonObject} from './MypyUnitValueEditor';
import type {TestTask} from './MypyUnitSuiteEditor';
import './resilience-lab.css';

type Target = {task: string; activity: string};
type Candidate = Target & {base: JsonObject; label: string; output: unknown};
const sameTarget = (row: JsonObject, target: Target) => row.task === target.task && row.activity === target.activity;

function candidates(cases: JsonObject[]) {
  const choices: Candidate[] = [];
  cases.forEach((base, index) => {
    if ((base.expectedStatus ?? 'completed') !== 'completed' || !Array.isArray(base.mocks)) return;
    for (const mock of base.mocks) {
      if (!isObject(mock) || !('output' in mock) || typeof mock.task !== 'string' || typeof mock.activity !== 'string') continue;
      choices.push({base, task: mock.task, activity: mock.activity, output: mock.output,
        label: `${index + 1}. ${base.name || base.task} · ${mock.task} / ${mock.activity}`});
    }
  });
  return choices;
}

const faultProfiles = [
  {label: 'Connection lost', type: 'ConnectionError', code: 'UNAVAILABLE'},
  {label: 'Request timed out', type: 'TimeoutError', code: 'TIMEOUT'},
  {label: 'Rate limited', type: 'HttpError', code: '429'},
  {label: 'Service unavailable', type: 'HttpError', code: '503'},
  {label: 'Access denied', type: 'HttpError', code: '403'},
];

function scenarios(choice: Candidate, fallback: string, failures: number, profile: typeof faultProfiles[number], sweep: boolean) {
  const {base, task, activity, output} = choice;
  const target = {task, activity};
  const fault = {fault: {type: profile.type, code: profile.code, message: 'Simulated fault · ' + profile.label}};
  const success = {output};
  const mocks = (behavior: JsonObject) => (base.mocks as JsonObject[]).map(mock =>
    sameTarget(mock, target) ? {...target, ...behavior} : mock);
  const fixture = {task: base.task, input: base.input, inputFormat: base.inputFormat,
    validateInput: base.validateInput, timeoutSeconds: base.timeoutSeconds, traceInvocations: true};
  const resultChecks = (base.assertions as JsonObject[] | undefined)?.filter(rule => (rule.on ?? 'result') === 'result') ?? [];
  const injected = {...target, on: 'fault', path: '/code', equals: profile.code};
  const healthy = {...base, name: 'Healthy dependency', traceInvocations: true,
    verify: [...((base.verify as JsonObject[] | undefined) ?? []).filter(row => !sameTarget(row, target)), {...target, times: 1}]};
  const recoveries = Array.from({length: sweep ? failures : 1}, (_, i) => {
    const count = sweep ? i + 1 : failures;
    return {...fixture, name: sweep ? `Recover on call ${count + 1}` : 'Temporary outage', expected: base.expected,
      mocks: mocks({sequence: [...Array(count).fill(fault), success]}),
      assertions: [...resultChecks, ...Array.from({length: count}, (_, n) => ({...injected, attempt: n + 1})),
        {...target, on: 'output', attempt: count + 1, path: '', equals: output}],
      verify: [{...target, times: count + 1}]};
  });
  const outage = {...fixture, name: 'Sustained outage', mocks: mocks(fault),
    expectedStatus: fallback ? 'completed' : 'failed', assertions: [injected],
    verifyOrder: fallback ? [target, {task, activity: fallback}] : []};
  return {cases: [healthy, ...recoveries, outage]};
}

export default function ResilienceLab({cases, tasks, create}: {
  cases: JsonObject[]; tasks: TestTask[]; create: (suite: JsonObject, name: string) => void;
}) {
  const choices = candidates(cases);
  const [index, setIndex] = useState(0);
  const [failures, setFailures] = useState(1);
  const [profile, setProfile] = useState(faultProfiles[0]);
  const [sweep, setSweep] = useState(false);
  const [selectedFallback, setFallback] = useState<string>();
  const choice = choices[index];
  const task = tasks.find(item => item.id === choice?.task);
  const dependency = task?.activities.find(item => item.id === choice?.activity);
  const advanced = dependency?.config?.advanced;
  const retries = isObject(advanced) && advanced.retryEnabled === true ? Number(advanced.retryCount) : 0;
  const fallback = selectedFallback ?? task?.transitions?.find(edge =>
    edge.source === choice?.activity && edge.type === 'error')?.target ?? '';
  return <div className="resilience-lab">
    <h3><FlaskConical size={18}/> Resilience Lab</h3>
    {!choice ? <p>Add a fixed output mock to a success case, or open the Resilience Lab example in Samples → MYPYUnit.</p> : <>
      <p>Choose a dependency called once per request. The lab raises simulated faults through the existing retry and error routes.</p>
      <div className="mypyunit-fields">
        <label>Baseline case and mock<select value={index} onChange={event => {
          setIndex(Number(event.target.value)); setFallback(undefined);
        }}>{choices.map((item, i) => <option key={i} value={i}>{item.label}</option>)}</select></label>
        <label>Fault profile<select value={profile.code} onChange={event => setProfile(faultProfiles.find(item => item.code === event.target.value)!)}>
          {faultProfiles.map(item => <option key={item.code} value={item.code}>{item.label} · {item.code}</option>)}
        </select></label>
        <label>Failures before recovery<select value={failures} onChange={event => setFailures(Number(event.target.value))}>
          {[1, 2, 3, 4, 5].map(n => <option key={n}>{n}</option>)}
        </select></label>
        <label>Expected outage behavior<select value={fallback} onChange={event => setFallback(event.target.value)}>
          <option value="">Task fails</option>
          {task?.activities.filter(item => item.id !== choice.activity).map(item =>
            <option key={item.id} value={item.id}>Complete via {item.name}</option>)}
        </select></label>
      </div>
      <label className="mypyunit-check"><input type="checkbox" checked={sweep} onChange={event => setSweep(event.target.checked)}/>Test every failure count from 1 to {failures}</label>
      {Number.isInteger(retries) && <p>Configured retries · {retries}. {failures > retries && 'Recovery exceeds this activity’s retry count. Use this case to check the limit.'}</p>}
      {!dependency && <p role="alert">Select a mock for an activity that still exists.</p>}
      <ol className="resilience-plan">
        <li><b>Healthy</b>Check the original success case and one call.</li>
        <li><b>Temporary outage</b>Check recovery on {sweep && failures > 1 ? 'calls 2 through ' : 'call '}{failures + 1}.</li>
        <li><b>Sustained outage</b>{fallback ? `Require completion via ${fallback}.` : 'Require task failure.'}</li>
      </ol>
      <button type="button" className="primary" disabled={!dependency} onClick={() =>
        create(scenarios(choice, fallback, failures, profile, sweep), `${choice.activity} resilience`.slice(0, 120))}>
        {sweep && failures > 1 ? `Create ${failures + 2} test cases` : 'Create three test cases'}
      </button>
    </>}
  </div>;
}

export type TraceStep = Target & {attempt: number; outcome: string};
export function ExecutionPaths({results}: {results: {
  case: number; name: string; mode: string; passed: boolean; durationMs: number;
  trace?: TraceStep[]; coverage: {times: number}[];
}[]}) {
  const traced = results.filter(result => result.trace?.length);
  if (!traced.length) return null;
  return <div className="resilience-lab">
    <h3><Activity size={18}/> Execution paths</h3>
    {traced.map(result => {
      const omitted = result.coverage.reduce((sum, item) => sum + item.times, 0) - result.trace!.length;
      return <div key={`${result.case}/${result.mode}`} className="resilience-route">
        <b>{result.name || `Case ${result.case}`} · {result.mode} · {result.passed ? 'Passed' : 'Failed'} · {result.durationMs} ms</b>
        <ol>{result.trace!.map((step, i) => <li key={i}>
          {i > 0 && <ArrowRight size={14} aria-hidden="true"/>}
          <span data-outcome={step.outcome} title={`${step.task} / ${step.activity} · ${step.outcome}`}>
            {step.outcome === 'fault' ? <CircleX size={15}/> : <CircleCheck size={15}/>}
            {step.activity}{step.attempt > 1 && ` #${step.attempt}`}{step.outcome === 'fault' && ' · fault'}
          </span>
        </li>)}</ol>
        {omitted > 0 && <small>{omitted} more invocations in coverage</small>}
      </div>;
    })}
  </div>;
}
