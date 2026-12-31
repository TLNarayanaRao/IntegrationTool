import { lazy, Suspense, useMemo, useRef, useState } from 'react';
import ModalLayer from './ModalLayer';
import MypyUnitSuiteEditor, {readVisualSuite, type TestTask} from './MypyUnitSuiteEditor';
import type {ProjectTestSuites} from './mypyUnitProjectSuites';
import './mypyunit-editor.css';
import ResilienceLab, {ExecutionPaths, type TraceStep} from './ResilienceLab';
import type {CaseToolRequest, LastStudioRun} from './MypyUnitTestTools';

const CaseBuilder = lazy(() => import('./MypyUnitTestTools'));
const SuiteCoverage = lazy(() => import('./MypyUnitTestTools').then(module => ({default: module.SuiteCoverage})));

type Mode = 'Run' | 'Debug';
type Result = { case: number; name: string; mode: Mode; passed: boolean; status: string; durationMs: number; errors: string[];
  order?: { task: string; activity: string; attempt: number }[];
  trace?: TraceStep[];
  coverage: { task: string; activity: string; times: number; mocked: boolean }[];
  /** Only for a failed case: why the job failed, what it returned, and which activities need a mock. */
  reason?: string; actual?: unknown; missingMocks?: { task: string; activity: string }[] };
type Report = {results: Result[]; complete: boolean; planned: number; passed: boolean; validatedCases?: number};
type CaseSummary = {number: number; name: string; task: string};
const outcomeId = (result: Result) => `${result.case}/${result.mode}`;
export type MypyUnitDraft = {source: string; baseline: string; name: string; selected: string};
const formatSuite = (suite: unknown) => JSON.stringify(suite, null, 2);

export default function MypyUnitDialog({taskId, tasks, environment, environments, retryProperties, example, initialSuite, openSuite, draft, projectSuites, setProjectSuites, run, close, caseTools, lastRun}: {
  retryProperties?: Record<string, {key:string; value:unknown}[]>;
  caseTools?: CaseToolRequest; lastRun?: LastStudioRun;
  taskId: string; environment: string; environments: string[]; example?: boolean; initialSuite?: string;
  /** A suite of the Tests folder to open; an empty name starts a new one. */
  openSuite?: string;
  tasks: TestTask[];
  draft?: MypyUnitDraft;
  projectSuites: ProjectTestSuites;
  setProjectSuites: (suites: ProjectTestSuites) => void;
  run: (suite: unknown, options: {environment: string; modes: Mode[]; caseNumbers?: number[]; validateOnly?: boolean}) => Promise<Report>;
  close: (draft: MypyUnitDraft) => void;
}) {
  const names = Object.keys(projectSuites).sort((a, b) => a.localeCompare(b));
  const blankSuite = () => formatSuite({cases: [{task: tasks.find(task => task.id === taskId && !task.library_origin)?.id ??
    tasks.find(task => !task.library_origin)?.id ?? '', input: {}, expected: {}, mocks: [], verify: []}]});
  const [selected, setSelected] = useState(draft?.selected ?? openSuite ?? (initialSuite ? '' : names[0] ?? ''));
  const [name, setName] = useState(draft?.name ?? selected);
  const storedSource = selected && Object.prototype.hasOwnProperty.call(projectSuites, selected) ? formatSuite(projectSuites[selected]) : undefined;
  const [source, setSource] = useState(() =>
    (draft && draft.source !== draft.baseline ? draft.source : storedSource ?? draft?.source) ?? initialSuite ?? blankSuite());
  const baseline = useRef(draft && draft.source !== draft.baseline ? draft.baseline : source);
  const [editor, setEditor] = useState<'visual' | 'json' | 'lab' | 'build'>(() => readVisualSuite(source) ? 'visual' : 'json');
  const [editorVersion, setEditorVersion] = useState(0);
  const [report, setReport] = useState<Report | null>(null);
  const [mode, setMode] = useState<Mode | 'Both'>('Both');
  const [selectedEnvironment, setSelectedEnvironment] = useState(environment);
  const [busy, setBusy] = useState<'run' | 'validate' | null>(null);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [selectedCases, setSelectedCases] = useState<number[] | null>(null);
  const reportArea = useRef<HTMLElement>(null);
  const results = report?.results || [];
  const failed = results.filter(result => !result.passed);
  const visualSuite = useMemo(() => readVisualSuite(source), [source]);
  const nameOf = useMemo(() => {
    const names = new Map(tasks.flatMap(task => task.activities.map(item => [JSON.stringify([task.id, item.id]), [task.name, item.name]])));
    return (row: {task: string; activity: string}) => names.get(JSON.stringify([row.task, row.activity])) ?? [row.task, row.activity];
  }, [tasks]);
  const missingMocks = failed.some(result => result.missingMocks?.length);
  const cases = useMemo<CaseSummary[]>(() => {
    try {
      const parsed = JSON.parse(source);
      if (!Array.isArray(parsed?.cases) || parsed.cases.length > 100) return [];
      return parsed.cases.map((entry: {name?: unknown; task?: unknown} | null, index: number) => ({
        number: index + 1, name: typeof entry?.name === 'string' ? entry.name : '',
        task: typeof entry?.task === 'string' ? entry.task : '',
      }));
    } catch {
      return [];
    }
  }, [source]);
  const allCases = cases.map(entry => entry.number);
  const coverageFocus = useMemo(() => [...new Set((report?.results ?? []).map(result => cases[result.case - 1]?.task).filter(Boolean))], [report, cases]);
  const clearResult = () => {setReport(null); setError(''); setStatus('');};
  const updateSource = (value: string) => {setSource(value); setSelectedCases(null); clearResult();};
  const loadSource = (value: string) => {
    updateSource(value);
    setEditor(readVisualSuite(value) ? 'visual' : 'json');
    setEditorVersion(version => version + 1);
  };
  const mayReplace = () => source === baseline.current || window.confirm('Replace the unsaved edits in this suite?');
  const openSource = (value: string, suiteName = '') => {
    baseline.current = value;
    setSelected(suiteName);
    setName(suiteName);
    loadSource(value);
  };
  const closeDialog = () => close({source, baseline: baseline.current, name, selected});
  const addCases = (rows: Record<string, unknown>[]) => {
    const suite = readVisualSuite(source);
    if (!suite) throw new Error('Open Suite JSON to correct the suite structure before adding cases.');
    // Replace the untouched starter case of a new suite instead of keeping an empty placeholder.
    const existing = source === blankSuite() ? [] : suite.cases;
    if (existing.length + rows.length > 100) throw new Error(`A suite holds up to 100 cases; ${100 - existing.length} more fit.`);
    updateSource(formatSuite({...suite, cases: [...existing, ...rows]}));
    setEditorVersion(version => version + 1);
  };
  const editCases = (edit: (row: Record<string, unknown>, number: number) => Record<string, unknown>, text: string) => {
    if (!visualSuite) return;
    updateSource(formatSuite({...visualSuite, cases: visualSuite.cases.map((row, index) => edit(row, index + 1))}));
    setEditorVersion(version => version + 1);
    setStatus(text);
  };
  const addMissingMocks = () => editCases((row, number) => {
    const mocks = Array.isArray(row.mocks) ? row.mocks as Record<string, unknown>[] : [];
    const added = new Map(failed.filter(result => result.case === number).flatMap(result => result.missingMocks ?? [])
      .filter(item => !mocks.some(mock => mock.task === item.task && mock.activity === item.activity)).map(item => [JSON.stringify([item.task, item.activity]), item]));
    return added.size ? {...row, mocks: [...mocks, ...[...added.values()].map(item => ({...item, output: {}}))]} : row;
  }, 'Mocks added with an empty output. Open Mocks in each case, enter what the system returns, then run the suite again.');
  const storeSuite = () => {
    try {
      const key = name.trim();
      if (!key || Array.from(key).length > 120 || /[\p{C}\p{Zl}\p{Zp}]/u.test(key)) throw new Error('Enter a suite name with 1–120 printable characters.');
      if (!visualSuite?.cases.length) throw new Error('Provide a suite with 1–100 case objects before saving.');
      const collision = names.find(item => item.toLowerCase() === key.toLowerCase());
      if (collision && collision !== selected) throw new Error('A suite with that name exists. Open it to update it, or choose another name.');
      if (collision && collision !== key) throw new Error('Use the saved spelling to update this suite.');
      if (!collision && names.length >= 32) throw new Error('A project can hold up to 32 suites.');
      const suites = {...projectSuites, [key]: visualSuite};
      const bytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).length;
      if (bytes(visualSuite) > 1024 * 1024 || Object.values(suites).reduce((sum, suite) => sum + bytes(suite), 0) > 4 * 1024 * 1024) {
        throw new Error('Keep each suite within 1 MiB and all project suites within 4 MiB.');
      }
      setProjectSuites(suites);
      baseline.current = source;
      setSelected(key);
      setName(key);
      setError('');
      setStatus('Suite added to the project. Use Studio Save to keep the project changes.');
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not store the suite.');
    }
  };

  const execute = async (action: 'run' | 'validate' | 'retry') => {
    setError('');
    setStatus('');
    setBusy(action === 'validate' ? 'validate' : 'run');
    try {
      const suite = JSON.parse(source);
      const modes: Mode[] = mode === 'Both' ? ['Run', 'Debug'] : [mode];
      const options = {environment: selectedEnvironment, modes, caseNumbers: selectedCases ?? undefined};
      if (action === 'retry' && report) {
        const retried = new Set(failed.map(outcomeId));
        const merged = report.results.filter(result => !retried.has(outcomeId(result)));
        for (const retryMode of modes) {
          const caseNumbers = failed.filter(result => result.mode === retryMode).map(result => result.case);
          if (!caseNumbers.length) continue;
          const output = await run(suite, {...options, modes: [retryMode], caseNumbers});
          merged.push(...output.results);
        }
        merged.sort((a, b) => a.case - b.case || modes.indexOf(a.mode) - modes.indexOf(b.mode));
        const complete = merged.length === report.planned;
        setReport({...report, results: merged, complete, passed: complete && merged.every(result => result.passed)});
        setStatus(`Retried ${retried.size} failed ${retried.size === 1 ? 'execution' : 'executions'}.`);
      } else if (action === 'validate') {
        const output = await run(suite, {...options, caseNumbers: undefined, validateOnly: true});
        if (typeof output.validatedCases !== 'number') throw new Error('The runtime did not return suite validation results.');
        setStatus(`Validated ${output.validatedCases} ${output.validatedCases === 1 ? 'case' : 'cases'}.`);
      } else {
        setReport(null);
        const output = await run(suite, options);
        setReport(output);
        if (output.results.some(item => item.trace?.length)) {
          requestAnimationFrame(() => reportArea.current?.scrollIntoView({block: 'start'}));
        }
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'MYPYUnit failed');
    } finally {
      setBusy(null);
    }
  };

  const save = (contents: string, filename: string) => {
    const url = URL.createObjectURL(new Blob([contents], {type: 'application/json'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return <ModalLayer className="modal-backdrop" onKeyDown={event => {
    if (event.key === 'Escape' && !busy && !event.defaultPrevented) {event.stopPropagation(); closeDialog();}
  }}><div className="runtime-modal mypyunit-dialog" role="dialog" aria-modal="true" aria-labelledby="mypyunit-title">
    <header><b id="mypyunit-title">MYPYUnit</b><button type="button" aria-label="Close MYPYUnit" disabled={!!busy} onClick={closeDialog}>×</button></header>
    <main>
      <div className="mypyunit-actions" role="group" aria-label="Project test suites">
        <label>Project suite<select disabled={!!busy} value={selected} onChange={event => {
          const next = event.target.value;
          if (mayReplace()) openSource(next ? formatSuite(projectSuites[next]) : blankSuite(), next);
        }}><option value="">Unsaved suite</option>{names.map(item => <option key={item}>{item}</option>)}</select></label>
        <label>Suite name<input disabled={!!busy} value={name} maxLength={120} onChange={event => setName(event.target.value)}/></label>
        <button type="button" disabled={!!busy} onClick={storeSuite}>Save in project</button>
        <button type="button" disabled={!!busy} onClick={() => {if (mayReplace()) openSource(blankSuite());}}>New suite</button>
        {selected && <button type="button" disabled={!!busy} onClick={() => {
          if (!window.confirm(`Remove “${selected}” from the project?`)) return;
          setProjectSuites(Object.fromEntries(Object.entries(projectSuites).filter(([key]) => key !== selected)));
          setSelected('');
          setStatus('Suite removed from the project. Use Studio Save to keep the change.');
        }}>Remove saved suite</button>}
      </div>
      <div className="mypyunit-fields">
      <label>Environment <select value={selectedEnvironment} disabled={!!busy} onChange={event => {
        setSelectedEnvironment(event.target.value); clearResult();
      }}>{[...new Set([environment, ...environments])].map(item => <option key={item}>{item}</option>)}</select></label>
      <label>Execution mode <select value={mode} disabled={!!busy} onChange={event => {
        setMode(event.target.value as Mode | 'Both'); clearResult();
      }}><option value="Both">Run and Debug</option><option>Run</option><option>Debug</option></select></label>
      <label>Load a suite <input type="file" accept=".json,application/json" disabled={!!busy} onChange={async event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (!file || !mayReplace()) return;
        if (file.size > 1024 * 1024) { setError('Suite exceeds 1 MiB'); return; }
        try { openSource(await file.text()); }
        catch { setError('Could not read the suite file'); }
      }}/></label>
      </div>
      {example && <button type="button" disabled={!!busy} onClick={async () => {
        if (!mayReplace()) return;
        try {
          const response = await fetch('/samples/mypyunit-order-routing-suite.json');
          if (!response.ok) throw new Error('Example unavailable');
          openSource(await response.text());
        } catch { setError('Could not load the example suite'); }
      }}>Load sample suite</button>}
      <fieldset disabled={!!busy} className="mypyunit-editor-controls">
        <div className="mypyunit-actions" role="group" aria-label="Suite editor">
          <button type="button" aria-pressed={editor === 'visual'} onClick={() => setEditor('visual')}>Visual editor</button>
          <button type="button" aria-pressed={editor === 'json'} onClick={() => setEditor('json')}>Suite JSON</button>
          <button type="button" aria-pressed={editor === 'lab'} onClick={() => setEditor('lab')}>Resilience Lab</button>
          {caseTools && <button type="button" aria-pressed={editor === 'build'} onClick={() => setEditor('build')}
            title="Record a case from a live run or generate cases from the Start schema">Record &amp; generate</button>}
        </div>
        {editor === 'build' && caseTools ? <Suspense fallback={<p role="status">Loading case tools…</p>}>
          <CaseBuilder tasks={tasks} taskId={taskId} environment={selectedEnvironment} lastRun={lastRun} request={caseTools} add={addCases}/>
        </Suspense> :
        editor === 'json' ? <label>Suite JSON<textarea rows={12} value={source} spellCheck={false} onChange={event => updateSource(event.target.value)}/></label> :
          editor === 'lab' && visualSuite ? <ResilienceLab key={selectedEnvironment} cases={visualSuite.cases} tasks={tasks}
            properties={Object.fromEntries((retryProperties?.[selectedEnvironment] ?? []).map(row=>[row.key,row.value]))} create={(suite, title) => {
            if (!mayReplace()) return;
            openSource(formatSuite(suite));
            baseline.current = '';
            setName(title);
            setStatus('Scenarios ready. Choose Run suite to compare execution paths.');
          }}/> :
          visualSuite ? <MypyUnitSuiteEditor key={editorVersion} suite={visualSuite} tasks={tasks} taskId={taskId}
            change={suite => updateSource(JSON.stringify(suite, null, 2))}/> :
            <p role="alert">Open Suite JSON to correct the suite structure before editing it visually.</p>}
      </fieldset>
      {cases.length > 1 && <details>
        <summary>Cases to run · {selectedCases?.length ?? cases.length} of {cases.length}</summary>
        <button type="button" disabled={!!busy} onClick={() => {setSelectedCases(null); clearResult();}}>Select all</button>
        <button type="button" disabled={!!busy} onClick={() => {setSelectedCases([]); clearResult();}}>Clear selection</button>
        <div style={{maxHeight: '12rem', overflow: 'auto'}}>
          {cases.map(entry => <label key={entry.number} style={{display: 'block'}}>
            <input type="checkbox" disabled={!!busy} checked={(selectedCases ?? allCases).includes(entry.number)}
              onChange={event => {
                const selected = new Set(selectedCases ?? allCases);
                if (event.target.checked) selected.add(entry.number);
                else selected.delete(entry.number);
                setSelectedCases(allCases.filter(number => selected.has(number)));
                clearResult();
              }}/>
            Case {entry.number}{entry.name ? ` · ${entry.name}` : entry.task ? ` · ${entry.task}` : ''}
          </label>)}
        </div>
      </details>}
      {error && <p role="alert">{error}</p>}
      {status && <p role="status">{status}</p>}
      {report && <section ref={reportArea} tabIndex={-1} aria-live="polite" aria-label="Test results">
        <h3>{results.filter(result => result.passed).length} of {report.planned} executions passed</h3>
        <ExecutionPaths results={results.map(result => ({...result, trace: result.trace?.map(step => { const [task, activity] = nameOf(step); return {...step, task, activity}; })}))}/>
        <Suspense fallback={null}>
          <SuiteCoverage tasks={tasks} results={results} focus={coverageFocus}/>
        </Suspense>
        {!report.complete && <p role="status">The suite reached the Studio deadline. Results include completed executions.</p>}
        {failed.length > 0 && <button type="button" disabled={!!busy} onClick={() => void execute('retry')}>Rerun failed cases</button>}
        {missingMocks && <button type="button" disabled={!!busy || !visualSuite} title="A mock stands in for a system the test must not call"
          onClick={addMissingMocks}>Add the missing mocks</button>}
        <button type="button" disabled={!!busy} onClick={() => save(JSON.stringify({...report, results: results.map(({actual: _actual, reason: _reason, ...result}) => result)}, null, 2), 'mypyunit-results.json')}>Download results</button>
        {results.map(result => <details key={`${result.case}-${result.mode}`} open={!result.passed}>
          <summary>Case {result.case}{result.name ? ` · ${result.name}` : ''} · {result.mode} · {result.passed ? result.status === 'input_rejected' ? 'Passed (input rejected)' : 'Passed' : result.status === 'timeout' ? 'Timed out' : 'Failed'} · {result.durationMs} ms · {result.coverage.length} {result.coverage.length === 1 ? 'activity' : 'activities'}</summary>
          {result.errors.map(message => <p key={message}>{message}</p>)}
          {result.reason && <p>Reason: {result.reason}</p>}
          {!result.passed && 'actual' in result && <details><summary>Actual output</summary>
            <pre className="mypyunit-actual">{JSON.stringify(result.actual, null, 2)}</pre>
            {!!visualSuite?.cases[result.case - 1] && 'expected' in visualSuite.cases[result.case - 1] && <button type="button" disabled={!!busy}
              onClick={() => editCases((row, number) => number === result.case ? {...row, expected: result.actual} : row,
                `Case ${result.case} now expects this output. Check that it is correct, then run the suite again.`)}>Use as expected output</button>}
          </details>}
          {result.coverage.map(item => <div key={JSON.stringify([item.task, item.activity])}>
            {nameOf(item).join(' / ')} · {item.times} {item.times === 1 ? 'invocation' : 'invocations'}{item.mocked ? ' · mocked' : ''}
          </div>)}
          {!!result.order?.length && <ol aria-label="Observed invocation order">{result.order.map(item =>
            <li key={JSON.stringify([item.task, item.activity, item.attempt])}>{nameOf(item).join(' / ')} · attempt {item.attempt}</li>)}</ol>}
        </details>)}
      </section>}
    </main>
    <footer>
      <button type="button" onClick={closeDialog} disabled={!!busy}>Close</button>
      {report && <button type="button" onClick={() => reportArea.current?.focus()}>View results</button>}
      <button type="button" onClick={() => save(source, 'mypyunit-suite.json')} disabled={!!busy}>Save suite</button>
      <button type="button" onClick={() => void execute('validate')} disabled={!!busy}>{busy === 'validate' ? 'Validating…' : 'Validate suite'}</button>
      <button className="primary" type="button" onClick={() => void execute('run')} disabled={!!busy || selectedCases?.length === 0}>{busy === 'run' ? 'Running suite…' : 'Run suite'}</button>
    </footer>
  </div></ModalLayer>;
}
