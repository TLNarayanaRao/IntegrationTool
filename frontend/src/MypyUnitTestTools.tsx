import {useId, useMemo, useState} from 'react';
import {percent, suiteCoverage, type CoverageResult, type CoverageTask} from './mypyUnitTesting';
import {parseTestJson} from './MypyUnitValueEditor';
import './mypyunit-tools.css';

type Row = Record<string, unknown>;
export type CaseToolRequest = (action: 'record' | 'generate', body: Row) => Promise<unknown>;
export type LastStudioRun = {taskId: string; input: unknown; taskProperties?: Row};
type Recording = {status: string; case: Row; warnings: string[]; mocked: {task: string; activity: string; calls: number}[]};
type Generated = {taskId: string; contract: string; note: string; cases: Row[]};

const label = (task: CoverageTask) => task.name === task.id ? task.name : `${task.name} · ${task.id}`;
const message = (failure: unknown) => failure instanceof Error ? failure.message : String(failure);
const pretty = (value: unknown) => JSON.stringify(value, null, 2);
const sentWith = (run?: LastStudioRun) => run?.taskProperties && Object.keys(run.taskProperties).length ? pretty(run.taskProperties) : '';

/** Build MYPYUnit cases from a live recording or from the Start schema. */
export default function CaseBuilder({tasks, taskId, environment, lastRun, request, add}: {
  tasks: CoverageTask[]; taskId: string; environment: string; lastRun?: LastStudioRun;
  request: CaseToolRequest; add: (cases: Row[]) => void;
}) {
  const editable = tasks.filter(task => !task.library_origin);
  const initialTask = editable.find(task => task.id === (lastRun?.taskId ?? taskId))?.id ?? editable[0]?.id ?? '';
  const [recordTask, setRecordTask] = useState(initialTask);
  const [input, setInput] = useState(() => lastRun && lastRun.taskId === initialTask ? pretty(lastRun.input ?? {}) : '{}');
  const [callerProperties, setCallerProperties] = useState(() => lastRun?.taskId === initialTask ? sentWith(lastRun) : '');
  const [name, setName] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [recording, setRecording] = useState<Recording>();
  const [generateTask, setGenerateTask] = useState(initialTask);
  const [generated, setGenerated] = useState<Generated>();
  const [chosen, setChosen] = useState<number[]>([]);
  const [busy, setBusy] = useState<'record' | 'generate' | null>(null);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const ids = useId();
  const accept = (rows: Row[], text: string) => {
    setError(''); setStatus('');
    try { add(rows); setStatus(`${text} Run the suite, then choose Save in project to keep it.`); return true; }
    catch (failure) { setError(message(failure)); return false; }
  };

  const record = async () => {
    setError(''); setStatus(''); setRecording(undefined);
    const object = (text: string, what: string) => {
      let value: unknown;
      try { value = parseTestJson(text.trim() || '{}'); }
      catch (failure) { setError(failure instanceof SyntaxError ? `Enter ${what} as a JSON object.` : message(failure)); return; }
      if (value && typeof value === 'object' && !Array.isArray(value)) return value as Row;
      setError(`Enter ${what} as a JSON object.`);
    };
    const value = object(input, 'the task input'), taskProperties = value && object(callerProperties, 'the properties from the caller');
    if (!value || !taskProperties) return;
    setBusy('record');
    try {
      const result = await request('record', {taskId: recordTask, input: value, environment, confirmLive: true, ...(Object.keys(taskProperties).length ? {taskProperties} : {}), ...(name.trim() ? {name: name.trim()} : {})});
      setRecording(result as Recording);
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(null); }
  };
  const generate = async () => {
    setError(''); setStatus(''); setGenerated(undefined);
    setBusy('generate');
    try {
      const result = await request('generate', {taskId: generateTask}) as Generated;
      setGenerated(result);
      setChosen(result.cases.map((_, index) => index));
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(null); }
  };

  return <div className="mypyunit-tools" aria-busy={!!busy}>
    <section className="mypyunit-section" aria-labelledby={`${ids}-record`}>
      <h4 id={`${ids}-record`}>Record a case from a live run</h4>
      <p>Runs the task once, like Studio Run, in <b>{environment}</b>. Every connector call (HTTP, JDBC, messaging, files…) is recorded as a mock, so the saved case later runs offline. The task result becomes the expected output; timestamps and IDs are ignored automatically.</p>
      <div className="mypyunit-fields">
        <label>Task<select value={recordTask} disabled={!!busy} onChange={event => {setRecordTask(event.target.value); setRecording(undefined);}}>
          {editable.map(task => <option key={task.id} value={task.id}>{label(task)}</option>)}
        </select></label>
        <label>Case name<input value={name} maxLength={120} disabled={!!busy} placeholder="Recorded case" onChange={event => setName(event.target.value)}/></label>
      </div>
      <label>Task input (JSON object)<textarea rows={5} spellCheck={false} value={input} disabled={!!busy} onChange={event => setInput(event.target.value)}/></label>
      <label>Properties from the caller (JSON object, optional)<textarea rows={2} spellCheck={false} value={callerProperties} disabled={!!busy} placeholder={'{"orderId": "SO-1"}'}
        onChange={event => setCallerProperties(event.target.value)}/></label>
      <div className="mypyunit-actions">
        {lastRun && editable.some(task => task.id === lastRun.taskId) && <button type="button" disabled={!!busy} onClick={() => {
          setRecordTask(lastRun.taskId); setInput(pretty(lastRun.input ?? {})); setCallerProperties(sentWith(lastRun)); setRecording(undefined);
        }}>Use input from last Studio run ({lastRun.taskId})</button>}
      </div>
      <label className="mypyunit-check"><input type="checkbox" checked={confirmed} disabled={!!busy} onChange={event => setConfirmed(event.target.checked)}/>
        I understand connectors run live once and external systems may receive calls</label>
      <div className="mypyunit-actions">
        <button type="button" className="primary" disabled={!!busy || !confirmed || !recordTask} onClick={() => void record()}>
          {busy === 'record' ? 'Recording…' : 'Run and record'}</button>
      </div>
      {recording && <div role="status" className="mypyunit-tools-result">
        <p><b>{recording.status === 'completed' ? 'Run completed.' : 'Run failed — the case expects a failure.'}</b>{' '}
          {recording.mocked.length ? `${recording.mocked.length} connector ${recording.mocked.length === 1 ? 'activity' : 'activities'} recorded as mocks.` : 'No connector calls needed mocks.'}</p>
        {!!recording.mocked.length && <ul>{recording.mocked.map(row => <li key={`${row.task}/${row.activity}`}>{row.task} / {row.activity} · {row.calls} {row.calls === 1 ? 'call' : 'calls'}</li>)}</ul>}
        {Array.isArray(recording.case.ignorePaths) && !!recording.case.ignorePaths.length &&
          <p>Ignored volatile fields: <code>{(recording.case.ignorePaths as string[]).join(', ')}</code></p>}
        {recording.warnings.map(text => <p key={text} role="alert">{text}</p>)}
        <p>Recorded responses are stored in the project when you save the suite. Review them for sensitive data first.</p>
        <details><summary>Recorded case JSON</summary><textarea readOnly rows={10} spellCheck={false} aria-label="Recorded case JSON" value={pretty(recording.case)}/></details>
        <div className="mypyunit-actions"><button type="button" disabled={!!busy} onClick={() => {
          if (accept([recording.case], 'Recorded case added to the suite.')) setRecording(undefined);
        }}>Add case to suite</button></div>
      </div>}
    </section>
    <section className="mypyunit-section" aria-labelledby={`${ids}-generate`}>
      <h4 id={`${ids}-generate`}>Generate cases from the Start schema</h4>
      <p>Creates valid inputs (required fields only, lower and upper boundaries, nulls) and invalid edge cases (missing fields, wrong types, out-of-range or too-long values) from the task’s Start schema. Nothing runs until you run the suite.</p>
      <div className="mypyunit-fields">
        <label>Task<select value={generateTask} disabled={!!busy} onChange={event => {setGenerateTask(event.target.value); setGenerated(undefined);}}>
          {editable.map(task => <option key={task.id} value={task.id}>{label(task)}</option>)}
        </select></label>
        <div className="mypyunit-actions"><button type="button" disabled={!!busy || !generateTask} onClick={() => void generate()}>
          {busy === 'generate' ? 'Generating…' : 'Generate cases'}</button></div>
      </div>
      {generated && <div className="mypyunit-tools-result">
        <p role="status">{generated.contract} · {generated.cases.length} cases</p>
        {generated.note && <p>{generated.note}</p>}
        <fieldset className="mypyunit-tools-choices"><legend>Cases to add</legend>
          {generated.cases.map((item, index) => <label key={index} className="mypyunit-check">
            <input type="checkbox" checked={chosen.includes(index)} onChange={event => setChosen(current =>
              event.target.checked ? [...current, index].sort((a, b) => a - b) : current.filter(value => value !== index))}/>
            {String(item.name)}
          </label>)}
        </fieldset>
        <div className="mypyunit-actions">
          <button type="button" onClick={() => setChosen(generated.cases.map((_, index) => index))}>Select all</button>
          <button type="button" onClick={() => setChosen([])}>Clear</button>
          <button type="button" disabled={!chosen.length} onClick={() => {
            if (accept(chosen.map(index => generated.cases[index]),
              `${chosen.length} generated ${chosen.length === 1 ? 'case' : 'cases'} added to the suite.`)) setGenerated(undefined);
          }}>Add {chosen.length} {chosen.length === 1 ? 'case' : 'cases'} to suite</button>
        </div>
      </div>}
    </section>
    {error && <p role="alert">{error}</p>}
    {status && <p role="status">{status}</p>}
  </div>;
}

/** Suite coverage across every executed case: activities, Catch/error paths and transitions. */
export function SuiteCoverage({tasks, results, focus}: {tasks: CoverageTask[]; results: CoverageResult[]; focus: string[]}) {
  const report = useMemo(() => suiteCoverage(tasks, results, focus), [tasks, results, focus]);
  const [missingOnly, setMissingOnly] = useState(false);
  if (!report.length) return null;
  return <details className="mypyunit-section mypyunit-coverage" open>
    <summary>Coverage · {report.map(task => `${task.name} ${percent(task.activitiesCovered, task.activities.length)}%`).join(' · ')}</summary>
    <label className="mypyunit-check"><input type="checkbox" checked={missingOnly} onChange={event => setMissingOnly(event.target.checked)}/>Show only what the suite did not exercise</label>
    {report.map(task => <div key={task.id} className="mypyunit-coverage-task">
      <h4>{task.name}</h4>
      <p>Activities {task.activitiesCovered}/{task.activities.length} ({percent(task.activitiesCovered, task.activities.length)}%)
        {' · '}Catch and error paths {task.errorPathsCovered}/{task.errorPaths}
        {' · '}Transitions {task.transitionsCovered}/{task.transitions.length}</p>
      <div className="mypyunit-coverage-scroll">
        <table>
          <caption>Activity coverage for {task.name}</caption>
          <thead><tr><th scope="col">Activity</th><th scope="col">Type</th><th scope="col">Runs</th><th scope="col">Cases</th><th scope="col">Notes</th></tr></thead>
          <tbody>{task.activities.filter(item => !missingOnly || !item.runs).map(item => <tr key={item.id} data-covered={item.runs > 0}>
            <th scope="row">{item.name}</th><td>{item.type}</td>
            <td>{item.runs ? item.runs : <span className="mypyunit-coverage-miss">Not run</span>}</td>
            <td>{item.cases.join(', ')}</td>
            <td>{[item.errorPath && 'Error path', item.mocked && 'Mocked'].filter(Boolean).join(' · ')}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {!!task.transitions.length && <details>
        <summary>Transitions ({task.transitionsCovered}/{task.transitions.length})</summary>
        <ul>{task.transitions.filter(edge => !missingOnly || !edge.covered).map((edge, index) =>
          <li key={index}>{edge.covered ? '✓' : '✗'} {edge.source} → {edge.target}{edge.type !== 'success' ? ` (${edge.type})` : ''}
            {edge.covered ? '' : ' · not exercised'}</li>)}</ul>
        <p>A transition counts when both activities ran in the same case. Enable invocation tracing on a case for exact success and error routing.</p>
      </details>}
    </div>)}
  </details>;
}
