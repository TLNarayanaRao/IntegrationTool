import {useState} from 'react';
import {Activity, ArrowRight, CircleCheck, CircleX, FlaskConical} from 'lucide-react';
import {type JsonObject} from './MypyUnitValueEditor';
import type {TestTask} from './MypyUnitSuiteEditor';
import './resilience-lab.css';

import {candidates, faultProfiles, fitsRequest, plannedRetries, retrySettings, scenarios, type Target} from './resilienceScenarios';

export default function ResilienceLab({cases, tasks, properties, create}: {
  cases: JsonObject[]; tasks: TestTask[]; properties: JsonObject; create: (suite: JsonObject, name: string) => void;
}) {
  const choices = candidates(cases);
  const [index, setIndex] = useState(0);
  const [failures, setFailures] = useState(1);
  const [profile, setProfile] = useState(faultProfiles[0]);
  const [sweep, setSweep] = useState(false);
  const [matrix, setMatrix] = useState(false);
  const [simulate, setSimulate] = useState(true);
  const [skip, setSkip] = useState('');
  const [outcome, setOutcome] = useState<string>();
  const [expected, setExpected] = useState('');
  const [error, setError] = useState('');
  const [override, setOverride] = useState('');
  const [selectedFallback, setFallback] = useState<string>();
  const choice = choices[index];
  const task = tasks.find(item => item.id === choice?.task);
  const dependency = task?.activities.find(item => item.id === choice?.activity);
  const settings = retrySettings(dependency, properties);
  const key = (task:string, activity:string) => JSON.stringify([task,activity]);
  const handler = task?.transitions?.find(edge=>edge.source===choice?.activity && edge.type==='error')?.target;
  const selected = selectedFallback ?? (handler && task ? key(task.id,handler) : '');
  const options = tasks.map(t=>({task:t, items:t.activities.filter(a=>t.id!==choice?.task || a.id!==choice.activity)
    .map(a=>({key:key(t.id,a.id), label:a.name,target:{task:t.id,activity:a.id}}))}));
  const items = options.flatMap(group=>group.items);
  const fallback = items.find(a=>a.key===selected);
  const skipped = items.find(a=>a.key===skip);
  const renderOptions = (excluded='') => options.map(group=>
    <optgroup key={group.task.id} label={group.task.name}>
      {group.items.filter(item=>item.key!==excluded).map(item=>
        <option key={item.key} value={item.key}>{group.task.name} / {item.label}</option>)}
    </optgroup>);
  const action = (dependency?.config?.errorPolicy as JsonObject | undefined)?.action;
  const completed = outcome ? outcome==='completed' : !!fallback || action==='continue' || action==='ignore';
  const profiles = matrix && !settings.unknownFilter ? faultProfiles : [profile];
  const ready = !settings.unknown || (/^\d+$/.test(override) && Number(override)<=100);
  const policy = settings.unknown ? {...settings,count:Number(override)} : settings;
  const budgets = profiles.map(item=>plannedRetries(item,policy));
  const recoveries = budgets.reduce((sum,n)=>sum+Math.min(sweep?failures:1,n),0);
  const total = 1 + recoveries + profiles.length;
  const generate = () => {
    let result: unknown;
    if (completed && expected.trim()) {
      try { result = JSON.parse(expected); }
      catch { setError('Enter valid JSON for the expected outage result or leave it blank.'); return; }
    }
    const suite = scenarios(choice, fallback?.target, skipped?.target, failures, profiles, sweep, simulate, policy, completed, result);
    if (suite.cases.some(row=>['assertions','verify','verifyOrder'].some(key=>Array.isArray(row[key]) && row[key].length>1000))
        || !fitsRequest(suite.cases)) {
      setError('Generated suite exceeds the size or assertion limit. Use smaller fixtures or fewer profiles.');
      return;
    }
    create(suite, (choice.activity+' resilience').slice(0,120));
  };
  return <div className="resilience-lab" onChange={()=>setError('')}>
    <h3><FlaskConical size={18}/> Resilience Lab</h3>
    {!choice ? <p>Use a success case without injected faults and a fixed output mock called once, or open Samples → MYPYUnit → Resilience Lab.</p> : <>
      <div className="mypyunit-fields">
        <label>Baseline case and mock<select value={index} onChange={event => {
          setIndex(Number(event.target.value)); setFallback(undefined); setSkip(''); setOverride(''); setOutcome(undefined); setExpected(''); setMatrix(false);
        }}>{choices.map((item, i) => <option key={i} value={i}>{item.label}</option>)}</select></label>
        <label>Fault profile<select disabled={matrix && !settings.unknownFilter} value={profile.code} onChange={event => setProfile(faultProfiles.find(item => item.code === event.target.value)!)}>
          {faultProfiles.map(item => <option key={item.code} value={item.code}>{item.label} · {item.code}</option>)}
        </select></label>
        <label>Failures before recovery<select value={failures} disabled={!recoveries} onChange={event => setFailures(Number(event.target.value))}>
          {[1, 2, 3, 4, 5].map(n => <option key={n}>{n}</option>)}
        </select></label>
        <label>Required outage activity<select value={selected} onChange={event => {
          setFallback(event.target.value);
          if (event.target.value===skip) setSkip('');
        }}>
          <option value="">No handler check</option>
          {renderOptions()}
        </select></label>
        <label>Expected outage behavior<select value={completed?'completed':'failed'} onChange={event=>setOutcome(event.target.value)}>
          <option value="failed">Task fails</option>
          <option value="completed">Task completes</option>
        </select></label>
        <label>Must not run during outage<select value={skip} onChange={event=>setSkip(event.target.value)}>
          <option value="">No extra check</option>
          {renderOptions(selected)}
        </select></label>
        {completed && <label>Expected outage result (optional JSON)
          <textarea rows={2} placeholder='{"accepted":false}' value={expected} onChange={event=>setExpected(event.target.value)}/></label>}
        {settings.unknown && <label>Expected retries per selected fault (dynamic policy)
          <input type="number" min="0" max="100" value={override} onChange={event=>setOverride(event.target.value)}/></label>}
      </div>
      <label className="mypyunit-check"><input type="checkbox" disabled={!recoveries} checked={sweep} onChange={event => setSweep(event.target.checked)}/>Test every failure count from 1 to {failures}</label>
      <label className="mypyunit-check"><input type="checkbox" className="lab-matrix" disabled={settings.unknownFilter} checked={matrix && !settings.unknownFilter} onChange={event => setMatrix(event.target.checked)}/>Test all {faultProfiles.length} fault profiles</label>
      <label className="mypyunit-check"><input type="checkbox" checked={simulate} onChange={event=>setSimulate(event.target.checked)}/>Simulate waits for mocked retries</label>
      {settings.unknownFilter && <p>Unresolved fault filter. Test one profile at a time.</p>}
      {!dependency && <p role="alert">Select a mock for an activity that still exists.</p>}
      {ready && <><p>Expected retries · {profiles.map((item,i)=>item.code+' × '+budgets[i]).join(' · ')}</p>
      <ol className="resilience-plan">
        <li><b>Healthy</b>Check the original success case and one call.</li>
        <li><b>Recovery · {recoveries}</b>{recoveries ? 'Check each fault and recovery up to the retry limit.' : 'No retry for the selected faults.'}</li>
        <li><b>Outages · {profiles.length}</b>{completed ? 'Expect completion.' : 'Expect failure.'}{fallback && ' Require '+fallback.label+' after the final attempt.'}</li>
      </ol></>}
      {error && <p role="alert">{error}</p>}
      <button type="button" className="primary" disabled={!dependency || !ready || (!!selected && !fallback)} onClick={generate}>
        {!ready ? 'Enter expected retries' : total===3 ? 'Create three test cases' : 'Create '+total+' test cases'}
      </button>
    </>}
  </div>;
}

export type TraceStep = Target & {attempt: number; outcome: string; simulatedDelaySeconds?: number};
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
            {step.simulatedDelaySeconds != null && ' · simulated wait '+step.simulatedDelaySeconds+'s'}
          </span>
        </li>)}</ol>
        {omitted > 0 && <small>{omitted} more invocations in coverage</small>}
      </div>;
    })}
  </div>;
}
