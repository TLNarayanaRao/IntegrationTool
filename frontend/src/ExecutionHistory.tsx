import { useEffect, useState } from "react";
import ModalLayer from "./ModalLayer";
import type { LaunchOptions } from "./executionSetup";
import TrackedFieldChips from "./TrackedFieldChips";
import type { TrackedFieldValue } from "./trackedFields";
import { compareExecutions, rowDiffers, type ActivityRun, type ComparableExecution, type ComparisonRow, type OutputEntry } from "./runComparison";
import "./execution-history.css";

type PathEvent = {
  kind: string; taskId?: string; taskName?: string; activityId?: string; activityName?: string;
  targetActivityId?: string; targetName?: string; transitionLabel?: string; transitionType?: string;
  job?: number; threadId?: number; targetThreadId?: number; runId?: string; outcome?: string; reason?: string; durationMs?: number;
  groups?: { id: string; iteration: number }[];
};
type Summary = {
  id: string; mode: "run" | "debug"; status: string; taskId: string; taskName: string; environment: string;
  startedAt: string; replayAvailable: boolean; outputsAvailable?: boolean; traceDisabled?: boolean; failure?: PathEvent & { message: string };
  trackedFields?: TrackedFieldValue[];
};
type Detail = Summary & { path: PathEvent[]; omitted: number; replay?: Omit<LaunchOptions, "environment" | "capture"> & { capture?: boolean };
  outputs?: ComparableExecution["outputs"] };

const formatMs = (value?: number) => typeof value === "number" ? `${value.toFixed(1)} ms` : "—";
const runLabel = (run?: ActivityRun) => run ? `${run.outcome}${run.count > 1 ? ` ×${run.count}` : ""}` : "not run";
const outputText = (entry?: OutputEntry) => !entry ? "(no output)" : entry.truncated
  ? `${entry.preview}… (${(entry.bytes || 0).toLocaleString()} bytes, truncated)` : JSON.stringify(entry.output, null, 2);
const outputLabel: Record<ComparisonRow["output"], string> = {
  same: "Output same", different: "Output differs", "only-left": "Output only in first run", "only-right": "Output only in second run",
  unavailable: "Outputs not saved",
};

function CompareExecutions({ left, right, onInspect }: { left: Detail; right: Detail; onInspect: (taskId: string, activityId: string) => void }) {
  const [changedOnly, setChangedOnly] = useState(true);
  const rows = compareExecutions(left, right);
  const shown = changedOnly ? rows.filter(rowDiffers) : rows;
  const when = (entry: Detail) => `${entry.mode === "debug" ? "Debug" : "Run"} · ${entry.status} · ${new Date(entry.startedAt).toLocaleString()}`;
  return <section className="execution-history-compare" aria-label="Compare executions">
    <div className="execution-history-compare-heads"><p><b>1</b> {when(left)}</p><p><b>2</b> {when(right)}</p></div>
    {(!left.outputs || !right.outputs) && <p>Outputs are compared only when both executions were started with “Save input in execution history”. Outcomes and timings are compared from the recorded paths.</p>}
    <label className="execution-history-compare-filter"><input type="checkbox" checked={changedOnly} onChange={event => setChangedOnly(event.target.checked)}/> Only activities that differ ({rows.filter(rowDiffers).length} of {rows.length})</label>
    {!shown.length && <p>{rows.length ? "No differences in outcome, invocations or saved outputs." : "No activity steps were recorded for these executions."}</p>}
    <ol className="execution-history-compare-rows">{shown.map(row => <li key={row.key}>
      <details open={rowDiffers(row) && shown.length <= 20}>
        <summary><b>{row.activityName}</b> <small>{row.taskName}</small>
          <span className="execution-history-compare-cells">
            <span>1: {runLabel(row.left)} · {formatMs(row.left?.durationMs)}</span>
            <span>2: {runLabel(row.right)} · {formatMs(row.right?.durationMs)}{row.durationDeltaMs !== undefined && ` (${row.durationDeltaMs >= 0 ? "+" : ""}${row.durationDeltaMs.toFixed(1)} ms)`}</span>
            <span data-output={row.output}>{outputLabel[row.output]}</span>
          </span></summary>
        {!!row.changedPaths.length && <p>Changed fields: <code>{row.changedPaths.join(", ")}</code></p>}
        {row.output !== "unavailable" && row.output !== "same" && <div className="execution-history-compare-outputs">
          <pre aria-label={`First output of ${row.activityName}`}>{outputText(row.leftOutput)}</pre>
          <pre aria-label={`Second output of ${row.activityName}`}>{outputText(row.rightOutput)}</pre>
        </div>}
        <button type="button" onClick={() => onInspect(row.taskId, row.activityId)}>Open activity</button>
      </details>
    </li>)}</ol>
  </section>;
}

async function readHistory<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, cache: "no-store" });
  if (!response.ok) throw new Error(response.status === 404 ? "This project or execution is no longer available." : "Could not load execution history.");
  return response.json();
}

export default function ExecutionHistory({ projectId, taskIds, environments, busy, onClose, onInspect, onReplay }: {
  projectId: string; taskIds: string[]; environments: string[]; busy: boolean; onClose: () => void;
  onInspect: (taskId: string, activityId: string) => boolean;
  onReplay: (mode: Summary["mode"], taskId: string, options: LaunchOptions) => void;
}) {
  const [entries, setEntries] = useState<Summary[]>();
  const [loadedDetail, setDetail] = useState<Detail>();
  const [selected, setSelected] = useState("");
  const [mode, setMode] = useState("");
  const [businessKey, setBusinessKey] = useState("");
  const [job, setJob] = useState("");
  const [revision, setRevision] = useState(0);
  const [listError, setListError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [review, setReview] = useState(false);
  const [limit, setLimit] = useState(150);
  const [compareId, setCompareId] = useState("");
  const [loadedCompare, setCompare] = useState<Detail>();
  const detail = loadedDetail?.id === selected ? loadedDetail : undefined;
  const compared = compareId && loadedCompare?.id === compareId ? loadedCompare : undefined;
  const url = `/api/projects/${encodeURIComponent(projectId)}/execution-history`;

  useEffect(() => {
    const controller = new AbortController();
    readHistory<{ executions: Summary[] }>(url, controller.signal).then(result => {
      setEntries(result.executions); setListError("");
    }).catch(error => { if (!controller.signal.aborted) setListError(error.message); });
    return () => controller.abort();
  }, [url, revision]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    readHistory<Detail>(`${url}/${encodeURIComponent(selected)}`, controller.signal).then(setDetail)
      .catch(error => { if (!controller.signal.aborted) setDetailError(error.message); });
    return () => controller.abort();
  }, [url, selected, revision]);

  useEffect(() => {
    if (!compareId) return;
    const controller = new AbortController();
    readHistory<Detail>(`${url}/${encodeURIComponent(compareId)}`, controller.signal).then(setCompare)
      .catch(error => { if (!controller.signal.aborted) { setDetailError(error.message); setCompareId(""); } });
    return () => controller.abort();
  }, [url, compareId, revision]);

  const open = (id: string) => {
    if (id === selected) return;
    setSelected(id); setDetail(undefined); setDetailError(""); setReview(false); setJob(""); setLimit(150); setCompareId("");
  };
  const inspect = (taskId?: string, activityId?: string) => {
    if (!taskId || !activityId || !onInspect(taskId, activityId)) setDetailError("That activity is no longer in the current project.");
  };
  const replay = detail?.replay;
  const canReplay = !!(replay && detail && taskIds.includes(detail.taskId) && environments.includes(detail.environment) && !busy);
  const path = detail?.path.filter(event => !job || String(event.job) === job) || [];
  const jobs = [...new Set(detail?.path.flatMap(event => event.job ? [event.job] : []))];
  // Business keys (tracked fields): "SO-1001" matches any field value, "orderNumber=SO-1001" one field.
  const keyFilter = businessKey.trim().toLowerCase();
  const keyMatches = (entry: Summary) => {
    if (!keyFilter) return true;
    const [name, value] = keyFilter.includes("=") ? keyFilter.split(/=(.*)/s, 2).map(part => part.trim()) : ["", keyFilter];
    return !!entry.trackedFields?.some(field => (!name || field.name.toLowerCase() === name) && field.value.toLowerCase().includes(value));
  };
  const listed = entries?.filter(entry => (!mode || mode === entry.mode) && keyMatches(entry)) || [];
  return <ModalLayer className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section aria-label="Execution history" aria-modal="true" role="dialog" className="runtime-modal execution-history"
      onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      <header><b>Execution history</b><button type="button" aria-label="Close execution history" autoFocus onClick={onClose}>×</button></header>
      <main>
        <aside aria-label="Past executions">
          <div className="execution-history-controls">
            <select aria-label="Execution mode" value={mode} onChange={event => { setMode(event.target.value); open(""); }}>
              <option value="">Run and Debug</option><option value="run">Run</option><option value="debug">Debug</option>
            </select>
            <button type="button" onClick={() => { setListError(""); setDetailError(""); setDetail(undefined); setReview(false); setRevision(value => value + 1); }}>Refresh</button>
            <input type="search" className="execution-history-key-filter" aria-label="Filter by business key value" maxLength={260}
              placeholder="Business key, e.g. orderNumber=SO-1001" value={businessKey} onChange={event => setBusinessKey(event.target.value)}/>
          </div>
          {listError ? <p role="alert">{listError}</p> : !entries ? <p>Loading executions…</p> :
            !listed.length ? <p>{keyFilter ? "No executions recorded that business key value." : "No executions in history."}</p> :
            listed.map(entry => <button type="button" key={entry.id}
              className="execution-history-entry" aria-pressed={selected === entry.id} onClick={() => open(entry.id)}>
              <strong>{entry.taskName}</strong><small>{entry.mode === "run" ? "Run" : "Debug"} · {entry.status} · {entry.environment}</small>
              <small>{new Date(entry.startedAt).toLocaleString()}</small>
              {!!entry.trackedFields?.length && <small className="execution-history-keys">
                {entry.trackedFields.slice(0, 3).map(field => `${field.name} ${field.value}`).join(" · ")}</small>}
            </button>)}
        </aside>
        <article aria-label="Recorded execution">
          {detailError && <p role="alert">{detailError}</p>}
          {!detail ? <p>{selected ? detailError ? "Select another execution or refresh." : "Loading recorded path…" : "Select an execution to inspect its recorded path."}</p> : <>
            <h3>{detail.taskName} · {detail.mode === "debug" ? "Debug" : "Run"} · {detail.status}</h3>
            {(entries?.length || 0) > 1 && <label className="execution-history-compare-pick">Compare with
              <select value={compareId} onChange={event => { setCompare(undefined); setCompareId(event.target.value); }}>
                <option value="">No comparison · show recorded path</option>
                {entries?.filter(entry => entry.id !== detail.id).map(entry => <option key={entry.id} value={entry.id}>
                  {entry.taskName} · {entry.mode === "run" ? "Run" : "Debug"} · {entry.status} · {new Date(entry.startedAt).toLocaleString()}{entry.outputsAvailable ? " · outputs saved" : ""}
                </option>)}
              </select></label>}
            {compareId && !compared && <p>Loading the execution to compare…</p>}
            {compared && <CompareExecutions left={compared.startedAt <= detail.startedAt ? compared : detail}
              right={compared.startedAt <= detail.startedAt ? detail : compared} onInspect={inspect}/>}
            {!compareId && <>
            <TrackedFieldChips fields={detail.trackedFields}/>
            {detail.failure && <section className="execution-history-failure">
              <strong>{detail.status === "failed" ? "Failure" : "Recorded activity error"}</strong>
              <p>{detail.failure.message}</p>
              {detail.failure.activityId && <button type="button" onClick={() => inspect(detail.failure?.taskId, detail.failure?.activityId)}>Open failed activity</button>}
            </section>}
            {jobs.length > 1 && <label>Debug job <select value={job} onChange={event => { setJob(event.target.value); setLimit(150); }}>
              <option value="">All jobs</option>{jobs.map(number => <option key={number} value={number}>Job {number}</option>)}
            </select></label>}
            {detail.omitted > 0 && <p>{detail.omitted.toLocaleString()} earlier path events are outside the retained window.</p>}
            {!path.length && <p>{detail.traceDisabled ? "Thread and transition capture was disabled for this Debug session." : "No path events were captured."}</p>}
            <ol className="execution-history-path">{path.slice(0, limit).map((event, index) => <li key={index}>
              <span><b>{event.activityName || event.kind}</b>{event.targetName && <> → {event.targetName}</>}
                <small>{[event.taskName, event.job && `Job ${event.job}`, event.threadId && `Thread ${event.threadId}`,
                  event.targetThreadId && `Related thread ${event.targetThreadId}`,
                  event.runId && `Run ${event.runId.slice(0, 8)}`, event.transitionLabel || event.transitionType || event.reason || event.outcome || event.kind,
                  event.groups?.length && `Iterations ${event.groups.map(group => group.iteration).join(" / ")}`,
                  typeof event.durationMs === "number" && `${event.durationMs.toFixed(1)} ms`].filter(Boolean).join(" · ")}</small></span>
              {event.activityId && <button type="button" onClick={() => inspect(event.taskId, event.activityId)}>Open</button>}
            </li>)}</ol>
            {path.length > limit && <button type="button" onClick={() => setLimit(value => value + 150)}>Show more path events</button>}
            </>}
            {!replay && <p>Input for this execution was unavailable or was excluded from history.</p>}
            {review && replay && <section className="execution-history-replay" aria-label="Review saved input">
              <h4>Rerun in {detail.environment}</h4>
              <p>The current task and environment settings will be used. Running again can repeat external writes or sends.</p>
              <pre>{replay.inputFormat === "xml" ? String(replay.input ?? "") : JSON.stringify(replay.input, null, 2)}</pre>
              <button type="button" disabled={!canReplay} onClick={() => onReplay(detail.mode, detail.taskId,
                { ...replay, environment: detail.environment, capture: replay.capture ?? true, retainHistoryInput: true })}>Start {detail.mode === "debug" ? "Debug" : "Run"} with saved input</button>
            </section>}
          </>}
        </article>
      </main>
      <footer>
        {replay && !canReplay && <small>{busy ? "Stop the current execution to rerun." : "The original task or environment is unavailable."}</small>}
        <button type="button" onClick={onClose}>Close</button>
        {!!replay && <button type="button" className="primary" disabled={!canReplay} aria-expanded={review} onClick={event => {
          setReview(value => !value);
          if (!review) { const panel = event.currentTarget.closest(".execution-history"); requestAnimationFrame(() => panel?.querySelector(".execution-history-replay")?.scrollIntoView({ block: "nearest" })); }
        }}>{review ? "Hide saved input" : "Review saved input"}</button>}
      </footer>
    </section>
  </ModalLayer>;
}
