import {useState, type ReactNode} from 'react';
import ValueEditor, {isObject, type JsonObject} from './MypyUnitValueEditor';
import {ignorePathError, volatilePaths} from './mypyUnitTesting';
import {assertionCheck, assertionChecks, assertionProblem, assertionTypes, logLevels, rangeBound, withAssertionCheck, withAssertionTarget, type AssertionCheck} from './mypyUnitAssertions';

export type TestTask = {id: string; name: string; library_origin?: unknown; activities: {id: string; name: string; type?: string; config?: JsonObject}[];
  transitions?: {source: string; target: string; type?: string}[]};
type Row = JsonObject;
type Update = (row: Row) => void;
const string = (value: unknown, fallback = '') => typeof value === 'string' ? value : fallback;
const rows = (value: unknown) => (Array.isArray(value) ? value : []) as Row[];
const without = (row: Row, ...keys: string[]) => Object.fromEntries(Object.entries(row).filter(([key]) => !keys.includes(key)));
const copy = (row: Row) => structuredClone(row);
const isRowList = (value: unknown): value is Row[] =>
  Array.isArray(value) && value.length <= 1000 && value.every(isObject);

export function readVisualSuite(source: string): (Row & {cases: Row[]}) | null {
  try {
    const suite: unknown = JSON.parse(source);
    if (!isObject(suite) || !isRowList(suite.cases) || suite.cases.length > 100) return null;
    for (const item of suite.cases) {
      if (['mocks', 'assertions', 'verify', 'verifyOrder'].some(key => key in item && !isRowList(item[key]))) return null;
      if (rows(item.mocks).some(mock => 'sequence' in mock && !isRowList(mock.sequence))) return null;
    }
    return {...suite, cases: suite.cases};
  } catch { /* The JSON editor keeps the draft available for correction. */ }
  return null;
}

function Choice({label, value, options, change}: {
  label: string; value: string; options: {value: string; label: string}[]; change: (value: string) => void;
}) {
  return <label>{label}<select value={value} onChange={event => change(event.target.value)}>
    {!options.some(option => option.value === value) && <option value={value}>{value ? `Unavailable · ${value}` : 'Select…'}</option>}
    {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
  </select></label>;
}

function NumberField({label, value, min = 1, max, change}: {
  label: string; value: unknown; min?: number; max?: number; change: (value: number | undefined) => void;
}) {
  return <label>{label}<input type="number" min={min} max={max} step={1} key={String(value)}
    defaultValue={typeof value === 'number' ? value : ''} onBlur={event => {
      const input = event.currentTarget;
      if (!input.value) change(undefined);
      else if (input.validity.valid) change(input.valueAsNumber);
      else input.value = typeof value === 'number' ? String(value) : '';
    }} onKeyDown={event => {if (event.key === 'Enter') event.currentTarget.blur();}}/></label>;
}

const namedOptions = (items: {id: string; name: string}[]) =>
  items.map(item => ({value: item.id, label: item.name === item.id ? item.name : `${item.name} · ${item.id}`}));
const options = (entries: [string, string][]) => entries.map(([value, label]) => ({value, label}));
const observeOptions = options([['result', 'Task result'], ['input', 'Activity input'], ['output', 'Activity output'],
  ['fault', 'Activity fault'], ['log', 'Job log entry']]);

function Target({tasks, row, change, attempt = false}: {tasks: TestTask[]; row: Row; change: Update; attempt?: boolean}) {
  const task = tasks.find(item => item.id === row.task);
  return <div className="mypyunit-fields">
    <Choice label="Task" value={string(row.task)} options={namedOptions(tasks)} change={next =>
      change({...row, task: next, activity: tasks.find(item => item.id === next)?.activities[0]?.id ?? ''})}/>
    <Choice label="Activity" value={string(row.activity)} options={namedOptions(task?.activities ?? [])} change={activity => change({...row, activity})}/>
    {attempt && <NumberField label="Attempt" value={row.attempt ?? 1} change={value => change(value === undefined ? without(row, 'attempt') : {...row, attempt: value})}/>}
  </div>;
}

function editNumber(row: Row, key: string, value: number | undefined) {
  return value === undefined ? without(row, key) : {...row, [key]: value};
}

function RowList({label, entries, change, make, children, ordered = false}: {
  label: string; entries: Row[]; change: (rows: Row[]) => void; make: () => Row;
  children: (row: Row, update: Update) => ReactNode; ordered?: boolean;
}) {
  function move(index: number, offset: number) {
    const next = entries.slice();
    [next[index], next[index + offset]] = [next[index + offset], next[index]];
    change(next);
  }
  return <div className="mypyunit-list">
    {entries.map((row, index) => <fieldset key={index} className="mypyunit-row">
      <legend>{label} {index + 1}</legend>
      {children(row, next => change(entries.map((item, i) => i === index ? next : item)))}
      <div className="mypyunit-actions">
        {ordered && <>
          <button type="button" aria-label={`Move ${label} ${index + 1} up`} disabled={!index} onClick={() => move(index, -1)}>Move up</button>
          <button type="button" aria-label={`Move ${label} ${index + 1} down`} disabled={index === entries.length - 1} onClick={() => move(index, 1)}>Move down</button>
        </>}
        <button type="button" aria-label={`Remove ${label} ${index + 1}`} onClick={() => change(entries.filter((_, i) => i !== index))}>Remove</button>
      </div>
    </fieldset>)}
    <button type="button" disabled={entries.length >= 1000} onClick={() => change([...entries, make()])}>Add {label.toLowerCase()}</button>
  </div>;
}

function Outcome({row, change, sequence = false}: {row: Row; change: Update; sequence?: boolean}) {
  const kind = 'sequence' in row ? 'sequence' : 'fault' in row ? 'fault' : 'output';
  const fault = isObject(row.fault) ? row.fault : {};
  return <>
    <Choice label="Mock outcome" value={kind} options={options([
      ['output', 'Return output'], ['fault', 'Raise fault'], ...(sequence ? [['sequence', 'Sequence by attempt'] as [string, string]] : []),
    ])} change={next => {
      const base = without(row, 'output', 'fault', 'sequence', 'repeatLast');
      if (next === 'fault') change({...base, fault: {message: ''}});
      else if (next === 'sequence') change({...base, sequence: [without(row, 'task', 'activity')]});
      else change({...base, output: {}});
    }}/>
    {kind === 'output' && <ValueEditor label="Mock output" value={row.output} change={output => change({...row, output})}/>}
    {kind === 'fault' && <>
      <div className="mypyunit-fields">
        {(['message', 'type', 'code'] as const).map(key => <label key={key}>Fault {key}<input value={string(fault[key])} onChange={event =>
          change({...row, fault: {...fault, [key]: event.target.value}})}/></label>)}
      </div>
      <ValueEditor label="Fault details" objectOnly value={fault.details ?? {}} change={details => change({...row, fault: {...fault, details}})}/>
    </>}
    {kind === 'sequence' && sequence && <>
      <label className="mypyunit-check"><input type="checkbox" checked={row.repeatLast === true} onChange={event => change({...row, repeatLast: event.target.checked})}/>Repeat final outcome</label>
      <RowList label="Outcome" entries={rows(row.sequence)} ordered change={value => change({...row, sequence: value})}
        make={() => ({output: {}})}>{(item, update) => <Outcome row={item} change={update}/>}</RowList>
    </>}
  </>;
}

function IgnoredFields({row, change}: {row: Row; change: Update}) {
  const current = Array.isArray(row.ignorePaths) ? row.ignorePaths.filter((item): item is string => typeof item === 'string') : [];
  const [text, setText] = useState(current.join('\n'));
  const [error, setError] = useState('');
  const commit = (paths: string[]) => {
    const unique = [...new Set(paths.map(item => item.trim()).filter(Boolean))];
    const problem = ignorePathError(unique);
    setError(problem);
    if (problem) return;
    setText(unique.join('\n'));
    change(unique.length ? {...row, ignorePaths: unique} : without(row, 'ignorePaths'));
  };
  return <div className="mypyunit-list">
    <label>Ignore volatile fields (one JSON Pointer per line; * matches any key or row)
      <textarea rows={Math.min(6, Math.max(2, current.length + 1))} spellCheck={false} value={text} placeholder={'/createdAt\n/items/*/id'}
        aria-invalid={!!error} onChange={event => setText(event.target.value)} onBlur={() => commit(text.split('\n'))}/></label>
    {error && <p role="alert">{error}</p>}
    <button type="button" onClick={() => {
      const suggested = volatilePaths(row.expected);
      commit([...current, ...suggested]);
      if (!suggested.length) setError('No timestamps, UUIDs or run IDs were found in the exact output.');
    }}>Suggest timestamps and IDs</button>
  </div>;
}

function CaseEditor({row, change, tasks}: {row: Row; change: Update; tasks: TestTask[]}) {
  const status = string(row.expectedStatus, 'completed');
  const rejects = status === 'input_rejected';
  const xml = row.inputFormat === 'xml';
  const startTarget = () => {
    const task = tasks.find(item => item.id === row.task);
    return {task: task?.id ?? '', activity: task?.activities[0]?.id ?? ''};
  };
  const updateRows = (key: string) => (value: Row[]) => change({...row, [key]: value});
  return <>
    <div className="mypyunit-fields">
      <label>Case name<input maxLength={120} value={string(row.name)} onChange={event => change({...row, name: event.target.value})}/></label>
      <Choice label="Task under test" value={string(row.task)} options={namedOptions(tasks)} change={task => change({...row, task})}/>
      <NumberField label="Timeout (seconds)" value={row.timeoutSeconds} max={300} change={value => change(editNumber(row, 'timeoutSeconds', value))}/>
      <label className="mypyunit-check"><input type="checkbox" checked={row.simulateRetryDelays === true} onChange={e=>change({...row, simulateRetryDelays:e.target.checked})}/>Simulate waits for mocked retries</label>
      <label className="mypyunit-check" title="Records each activity attempt and its outcome so coverage can tell success and error routes apart">
        <input type="checkbox" checked={row.traceInvocations === true} onChange={event =>
          change(event.target.checked ? {...row, traceInvocations: true} : without(row, 'traceInvocations'))}/>Trace invocations (exact coverage)</label>
      <Choice label="Expected status" value={status} options={options([['completed', 'Completed'], ['failed', 'Task failed'], ['input_rejected', 'Start rejected input']])}
        change={expectedStatus => change({...row, expectedStatus})}/>
    </div>
    {status !== 'completed' && 'expected' in row && <p>Remove exact output to use this expected status.</p>}
    <details open className="mypyunit-section"><summary>Start input</summary>
      <Choice label="Input format" value={xml ? 'xml' : 'json'} options={options([['json', 'JSON object'], ['xml', 'XML document']])}
        change={inputFormat => change({...row, inputFormat})}/>
      {xml ? <label>XML document<textarea rows={6} value={string(row.input)} onChange={event => change({...row, input: event.target.value})}/></label> :
        <ValueEditor label="Input object" objectOnly value={isObject(row.input) ? row.input : {}} change={input => change({...row, input})}/>}
      {((xml && typeof row.input !== 'string') || (!xml && row.input !== undefined && !isObject(row.input))) &&
        <button type="button" onClick={() => change({...row, input: xml ? '' : {}})}>Initialize {xml ? 'XML' : 'JSON'} input</button>}
      {!xml && !rejects && <label className="mypyunit-check"><input type="checkbox" checked={row.validateInput === true}
        onChange={event => change({...row, validateInput: event.target.checked})}/>Validate against Start schema</label>}
      {(isObject(row.taskProperties) || row.taskProperties === undefined) && <ValueEditor label="Properties from the caller (optional)" objectOnly
        value={isObject(row.taskProperties) ? row.taskProperties : {}} change={value =>
          change(isObject(value) && Object.keys(value).length ? {...row, taskProperties: value} : without(row, 'taskProperties'))}/>}
    </details>
    <details className="mypyunit-section"><summary>Mocks ({rows(row.mocks).length})</summary>
      {rejects && <p>Start rejection cases must have zero mocks.</p>}
      <RowList label="Mock" entries={rows(row.mocks)} change={updateRows('mocks')} make={() => ({...startTarget(), output: {}})}>
        {(item, update) => <><Target tasks={tasks} row={item} change={update}/><Outcome row={item} change={update} sequence/></>}
      </RowList>
    </details>
    <details className="mypyunit-section"><summary>Assertions ({rows(row.assertions).length + Number('expected' in row)})</summary>
      {rejects && <p>Use zero invocation checks for Start rejection cases.</p>}
      {('expected' in row || status === 'completed') && <label className="mypyunit-check"><input type="checkbox" checked={'expected' in row}
        onChange={event => change(event.target.checked ? {...row, expected: {}} : without(row, 'expected', 'ignorePaths'))}/>Check exact output</label>}
      {'expected' in row && <ValueEditor label="Exact output" value={row.expected} change={expected => change({...row, expected})}/>}
      {'expected' in row && <IgnoredFields row={row} change={change}/>}
      <RowList label="Assertion" entries={rows(row.assertions)} change={updateRows('assertions')} make={() => ({on: 'result', path: '', exists: true})}>
        {(item, update) => {
          const on = string(item.on, 'result');
          const problem = assertionProblem(item);
          if (on === 'log') return <>
            <div className="mypyunit-fields">
              <Choice label="Observe" value={on} options={observeOptions} change={next => update(withAssertionTarget(item, next, startTarget))}/>
              <Choice label="Level" value={string(item.level)} options={[{value: '', label: 'Any level'}, ...logLevels.map(level => ({value: level, label: level}))]}
                change={level => update(level ? {...item, level} : without(item, 'level'))}/>
              <label>Message contains<input value={string(item.contains)} placeholder="Order rejected" onChange={event =>
                update(event.target.value ? {...item, contains: event.target.value} : without(item, 'contains'))}/></label>
              <label>Message matches (regular expression)<input value={string(item.matches)} placeholder="order \d+ failed" spellCheck={false} onChange={event =>
                update(event.target.value ? {...item, matches: event.target.value} : without(item, 'matches'))}/></label>
              <Choice label="Expect" value={item.exists === false ? 'absent' : 'logged'} options={options([['logged', 'Is logged'], ['absent', 'Is not logged']])}
                change={next => update({...item, exists: next === 'logged'})}/>
            </div>
            {problem && <p role="alert">{problem}</p>}
          </>;
          const check = assertionCheck(item);
          const range = isObject(item.range) ? item.range : {};
          const bound = (key: 'min' | 'max') => <label>{key === 'min' ? 'Minimum' : 'Maximum'}<input type="number" step="any"
            key={`${key}:${String(range[key] ?? '')}`} defaultValue={typeof range[key] === 'number' ? String(range[key]) : ''} onBlur={event => {
              const value = rangeBound(event.currentTarget.value);
              if (value === null) return;
              const next: JsonObject = {...range};
              if (value === undefined) delete next[key]; else next[key] = value;
              update({...item, range: next});
            }}/></label>;
          return <>
            <div className="mypyunit-fields">
              <Choice label="Observe" value={on} options={observeOptions} change={next => update(withAssertionTarget(item, next, startTarget))}/>
              <label>Field path<input value={string(item.path)} placeholder="/order/id" title="Leave blank for the entire value. Use / between field names." onChange={event => update({...item, path: event.target.value})}/></label>
              <Choice label="Check" value={check} options={assertionChecks.map(([value, label]) => ({value, label}))}
                change={next => update(withAssertionCheck(item, next as AssertionCheck))}/>
              {check === 'matches' && <label>Regular expression<input value={string(item.matches)} spellCheck={false} onChange={event => update({...item, matches: event.target.value})}/></label>}
              {check === 'range' && <>{bound('min')}{bound('max')}</>}
              {check === 'type' && <Choice label="Type" value={string(item.type)} options={assertionTypes.map(value => ({value, label: value}))}
                change={type => update({...item, type})}/>}
            </div>
            {on !== 'result' && <Target tasks={tasks} row={item} change={update} attempt/>}
            {check === 'contains' && <ValueEditor label="Contains (text, array item or object key)" value={item.contains} change={contains => update({...item, contains})}/>}
            {check === 'equals' && <ValueEditor label="Expected value" value={item.equals} change={equals => update({...item, equals})}/>}
            {problem && <p role="alert">{problem}</p>}
          </>;
        }}
      </RowList>
    </details>
    <details className="mypyunit-section"><summary>Invocation counts ({rows(row.verify).length}) and order ({rows(row.verifyOrder).length})</summary>
      <RowList label="Count check" entries={rows(row.verify)} change={updateRows('verify')} make={() => ({...startTarget(), times: rejects ? 0 : 1})}>
        {(item, update) => <><Target tasks={tasks} row={item} change={update}/><NumberField label="Invocations" value={item.times} min={0}
          change={value => update(editNumber(item, 'times', value))}/></>}
      </RowList>
      <RowList label="Order step" entries={rows(row.verifyOrder)} change={updateRows('verifyOrder')} make={startTarget} ordered>
        {(item, update) => <Target tasks={tasks} row={item} change={update} attempt/>}
      </RowList>
    </details>
  </>;
}

export default function MypyUnitSuiteEditor({suite, tasks, taskId, change}: {
  suite: Row & {cases: Row[]}; tasks: TestTask[]; taskId: string; change: (suite: Row) => void;
}) {
  const [index, setIndex] = useState(0);
  // The case after a removed one takes its place in the list, but none of its unsaved text.
  const [removed, setRemoved] = useState(0);
  const current = Math.min(index, suite.cases.length - 1);
  const selected = suite.cases[current];
  const editable = tasks.filter(task => !task.library_origin);
  const task = editable.find(item => item.id === taskId) ?? editable[0];
  const add = (row: Row) => {
    setIndex(suite.cases.length);
    change({...suite, cases: [...suite.cases, row]});
  };
  return <section aria-label="Visual case editor">
    <div className="mypyunit-actions">
      {!!suite.cases.length && <Choice label="Edit case" value={String(current)} options={suite.cases.map((item, i) => ({
        value: String(i), label: `${i + 1}. ${string(item.name) || string(item.task) || 'Untitled case'}`,
      }))} change={value => setIndex(Number(value))}/>}
      <button type="button" disabled={suite.cases.length >= 100 || !task} onClick={() => add({name: '', task: task?.id, input: {}, expected: {}})}>Add case</button>
      {selected && <>
        <button type="button" disabled={suite.cases.length >= 100} onClick={() => add({...copy(selected), name: (string(selected.name, 'Case') + ' copy').slice(0, 120)})}>Duplicate case</button>
        <button type="button" onClick={() => {
          setIndex(Math.max(0, current - 1));
          setRemoved(removed + 1);
          change({...suite, cases: suite.cases.filter((_, i) => i !== current)});
        }}>Remove case</button>
      </>}
    </div>
    {selected && <CaseEditor key={`${removed}:${current}`} row={selected} tasks={editable} change={next => change({...suite, cases: suite.cases.map((item, i) => i === current ? next : item)})}/>}
  </section>;
}
