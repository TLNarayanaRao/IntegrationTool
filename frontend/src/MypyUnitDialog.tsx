import { useState } from 'react';
import ModalLayer from './ModalLayer';

type Mode = 'Run' | 'Debug';
type Result = { case: number; name: string; mode: Mode; passed: boolean; status: string; durationMs: number; errors: string[];
  coverage: { task: string; activity: string; times: number; mocked: boolean }[] };
type Report = {results: Result[]; complete: boolean; planned: number; passed: boolean};

export default function MypyUnitDialog({taskId, environment, environments, example, initialSuite, run, close}: {
  taskId: string; environment: string; environments: string[]; example?: boolean; initialSuite?: string;
  run: (suite: unknown, options: {environment: string; modes: Mode[]; caseNumbers?: number[]}) => Promise<Report>; close: () => void;
}) {
  const [source, setSource] = useState(() => initialSuite ?? JSON.stringify({cases: [{task: taskId, input: {}, expected: {}, mocks: [], verify: []}]}, null, 2));
  const [report, setReport] = useState<Report | null>(null);
  const [mode, setMode] = useState<Mode | 'Both'>('Both');
  const [selectedEnvironment, setSelectedEnvironment] = useState(environment);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const results = report?.results || [];
  const failedCases = [...new Set(results.filter(result => !result.passed).map(result => result.case))];

  const execute = async (caseNumbers?: number[]) => {
    setError('');
    setReport(null);
    setBusy(true);
    try {
      const output = await run(JSON.parse(source), {environment: selectedEnvironment, modes: mode === 'Both' ? ['Run', 'Debug'] : [mode], caseNumbers});
      setReport(output);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'MYPYUnit failed');
    } finally {
      setBusy(false);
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

  return <ModalLayer className="modal-backdrop"><div className="runtime-modal" role="dialog" aria-modal="true" aria-labelledby="mypyunit-title" style={{maxHeight: 'calc(100dvh - 24px)'}}>
    <header><b id="mypyunit-title">MYPYUnit</b><button type="button" aria-label="Close MYPYUnit" disabled={busy} onClick={close}>×</button></header>
    <main style={{overflow: 'auto', minHeight: 0}}>
      <p>Run flow tests with connector mocks, field assertions and invocation checks.</p>
      <label>Environment <select value={selectedEnvironment} disabled={busy} onChange={event => {
        setSelectedEnvironment(event.target.value); setReport(null);
      }}>{[...new Set([environment, ...environments])].map(item => <option key={item}>{item}</option>)}</select></label>
      <label>Execution mode <select value={mode} disabled={busy} onChange={event => {
        setMode(event.target.value as Mode | 'Both'); setReport(null);
      }}><option value="Both">Run and Debug</option><option>Run</option><option>Debug</option></select></label>
      <label>Load a suite <input type="file" accept=".json,application/json" disabled={busy} onChange={async event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (!file) return;
        if (file.size > 1024 * 1024) { setError('Suite exceeds 1 MiB'); return; }
        try { setSource(await file.text()); setError(''); setReport(null); }
        catch { setError('Could not read the suite file'); }
      }}/></label>
      {example && <button type="button" disabled={busy} onClick={async () => {
        try {
          const response = await fetch('/samples/mypyunit-order-routing-suite.json');
          if (!response.ok) throw new Error('Example unavailable');
          setSource(await response.text()); setError(''); setReport(null);
        } catch { setError('Could not load the example suite'); }
      }}>Load sample suite</button>}
      <label style={{display: 'grid', gap: 6, marginTop: 12}}>Suite JSON<textarea rows={12} value={source} spellCheck={false} disabled={busy} onChange={event => {
        setSource(event.target.value); setReport(null); setError('');
      }}/></label>
      {error && <p role="alert">{error}</p>}
      {report && <section aria-live="polite" aria-label="Test results">
        <h3>{results.filter(result => result.passed).length} of {report.planned} executions passed</h3>
        {!report.complete && <p role="status">The suite reached the Studio deadline. Results include completed executions.</p>}
        {failedCases.length > 0 && <button type="button" disabled={busy} onClick={() => void execute(failedCases)}>Rerun failed cases</button>}
        <button type="button" disabled={busy} onClick={() => save(JSON.stringify(report, null, 2), 'mypyunit-results.json')}>Download results</button>
        {results.map(result => <details key={`${result.case}-${result.mode}`} open={!result.passed}>
          <summary>Case {result.case}{result.name ? ` · ${result.name}` : ''} · {result.mode} · {result.passed ? 'Passed' : result.status === 'timeout' ? 'Timed out' : 'Failed'} · {result.durationMs} ms · {result.coverage.length} activities</summary>
          {result.errors.map(message => <p key={message}>{message}</p>)}
          {result.coverage.map(item => <div key={JSON.stringify([item.task, item.activity])}>
            {item.task} / {item.activity} · {item.times} {item.times === 1 ? 'invocation' : 'invocations'}{item.mocked ? ' · mocked' : ''}
          </div>)}
        </details>)}
      </section>}
    </main>
    <footer><button type="button" onClick={close} disabled={busy}>Close</button><button type="button" onClick={() => save(source, 'mypyunit-suite.json')} disabled={busy}>Save suite</button><button className="primary" type="button" onClick={() => void execute()} disabled={busy}>{busy ? 'Running suite…' : 'Run suite'}</button></footer>
  </div></ModalLayer>;
}
