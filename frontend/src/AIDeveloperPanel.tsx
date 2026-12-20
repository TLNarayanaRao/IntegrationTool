import { lazy, Suspense, useEffect, useReducer, useRef, useState } from "react";
import { Bot, CheckCircle2, CircleAlert, CircleDashed, CircleSlash, LoaderCircle, Square } from "lucide-react";
import { readJsonBody } from "./aiRequestErrors";
import {
  defaultHardening, developerErrorMessage, developerReducer, developerRequestBody, developerTimeline, HARDENING_OPTIONS,
  initialDeveloperState, outcomeLabel, pollDelay, terminalJobStatus, type DeveloperMode, type DeveloperView, type TimelineStatus,
} from "./aiDeveloper";
import "./ai-developer.css";

const AIDeveloperAutonomy = lazy(() => import("./AIDeveloperAutonomy"));

type Props = {
  mode: DeveloperMode;
  requirement: string;
  project: unknown;
  projectId?: string;
  taskId?: string;
  disabled?: boolean;
  collectInputs: () => Promise<Record<string, unknown>>;
  onBusyChange?: (busy: boolean) => void;
  /** Apply the verified draft through the existing AI Build draft path. Throw to report a conflict. */
  onApply: (proposal: unknown, mode: DeveloperMode) => void;
};

const icons: Record<TimelineStatus, typeof Bot> = {
  pending: CircleDashed, running: LoaderCircle, done: CheckCircle2, failed: CircleAlert, skipped: CircleSlash, cancelled: Square,
};

const modeText: Record<DeveloperMode, string> = {
  new: "Plans the integration, builds it with AI Build, runs every generated MYPYUnit suite in Run and Debug with mocks, repairs failures and returns a verified draft.",
  append: "Adds the requested tasks, runs the existing and generated MYPYUnit suites before and after the change and repairs or reports regressions.",
  task: "Replaces the selected task, runs the project's existing MYPYUnit suites before and after the change and reports regressions.",
  project: "Replaces the project design and re-runs the existing MYPYUnit suites to show the impact of the change.",
};

export default function AIDeveloperPanel({ mode, requirement, project, projectId, taskId, disabled, collectInputs, onBusyChange, onApply }: Props) {
  const [state, dispatch] = useReducer(developerReducer, initialDeveloperState);
  const [applyError, setApplyError] = useState("");
  const [hardening, setHardening] = useState(defaultHardening);
  const [overrides, setOverrides] = useState<Record<string, string> | undefined>();
  const run = useRef<{ jobId: string; mode: DeveloperMode; base: unknown; controller: AbortController } | null>(null);
  const busy = state.phase === "starting" || state.phase === "running" || state.phase === "stopping";
  useEffect(() => { onBusyChange?.(busy); }, [busy, onBusyChange]);

  // Stop a running job when the dialog closes so it frees its slot on the server.
  useEffect(() => () => {
    const current = run.current;
    current?.controller.abort();
    if (current?.jobId) void fetch(`/api/ai/develop/${current.jobId}/cancel`, { method: "POST" }).catch(() => undefined);
  }, []);

  const poll = async (jobId: string, controller: AbortController) => {
    let polls = 0, since = 0;
    while (!controller.signal.aborted) {
      await new Promise(resolve => setTimeout(resolve, pollDelay(polls++)));
      if (controller.signal.aborted) return;
      const response = await fetch(`/api/ai/develop/${jobId}?since=${since}`, { signal: controller.signal, cache: "no-store" });
      const body = await readJsonBody(response);
      if (!response.ok || !body) throw new Error(developerErrorMessage(response.status, body, "Could not read the developer progress."));
      const view = body as DeveloperView;
      since = Math.max(since, view.lastSeq ?? since);
      dispatch({ type: "progress", view });
      if (terminalJobStatus(view.status)) {
        if (run.current?.jobId === jobId) run.current = { ...run.current, jobId: "" };
        return;
      }
    }
  };

  /** `answers` replays the run with the user's answers to the assumption ledger. */
  const start = async (answers?: Record<string, string>) => {
    if (busy || disabled) return;
    const controller = new AbortController();
    run.current = { jobId: "", mode, base: project, controller };
    setApplyError("");
    setOverrides(answers);
    dispatch({ type: "start" });
    try {
      const inputs = await collectInputs();
      const response = await fetch("/api/ai/develop", {
        method: "POST", headers: { "content-type": "application/json" }, signal: controller.signal,
        body: JSON.stringify(developerRequestBody(mode, requirement, {
          project: mode === "new" ? undefined : project, projectId, taskId, inputs, overrides: answers, hardening })),
      });
      const body = await readJsonBody(response);
      if (!response.ok || !body?.jobId) throw new Error(developerErrorMessage(response.status, body, "Could not start the autonomous developer."));
      run.current = { ...run.current, jobId: body.jobId };
      dispatch({ type: "started", jobId: body.jobId });
      await poll(body.jobId, controller);
    } catch (failure) {
      if (!controller.signal.aborted) dispatch({ type: "error", message: failure instanceof Error ? failure.message : "The autonomous developer stopped." });
    }
  };

  const stop = async () => {
    dispatch({ type: "stop" });
    const jobId = run.current?.jobId;
    if (!jobId) {
      run.current?.controller.abort();
      dispatch({ type: "error", message: "Stopped before the run started." });
      return;
    }
    try {
      const response = await fetch(`/api/ai/develop/${jobId}/cancel`, { method: "POST" });
      if (!response.ok) throw new Error(developerErrorMessage(response.status, await readJsonBody(response), "Could not stop the run."));
    } catch (failure) {
      dispatch({ type: "error", message: failure instanceof Error ? failure.message : "Could not stop the run." });
    }
  };

  const apply = () => {
    const result = state.result;
    if (!result?.proposal || !run.current) return;
    if (run.current.base !== project) {
      setApplyError("The project changed after the run started. Start a new run before applying.");
      return;
    }
    try {
      onApply(result.proposal, run.current.mode);
    } catch (failure) {
      setApplyError(failure instanceof Error ? failure.message : "The draft could not be applied.");
    }
  };

  const discard = () => {
    run.current = null;
    setApplyError("");
    dispatch({ type: "reset" });
  };

  const timeline = developerTimeline(state.events, state.status);
  const result = state.result;
  const report = result?.report;
  const tests = report?.finalTests;
  return <div className="ai-developer">
    <header>
      <span><Bot aria-hidden="true"/><b>{mode === "new" ? "Autonomous developer" : "Improve this project"}</b></span>
      {result && <span className={`ai-developer-outcome ${result.status.replace(/\s+/g, "-")}`} role="status">{outcomeLabel[result.status]}</span>}
    </header>
    <p className="ai-developer-intro">{modeText[mode]} Nothing is deployed or saved until you apply the draft.</p>
    <div className="ai-developer-actions">
      {!busy && <button type="button" className={result?.proposal ? undefined : "primary"} disabled={disabled || requirement.trim().length < 10} onClick={() => void start()}>
        {state.phase === "done" ? "Run again" : "Start autonomous run"}
      </button>}
      {busy && <button type="button" onClick={() => void stop()} disabled={state.phase === "stopping"}>
        <Square size={13} aria-hidden="true"/> {state.phase === "stopping" ? "Stopping…" : "Stop"}
      </button>}
      {result?.proposal && !busy && <>
        <button type="button" className="primary" onClick={apply}>Apply draft</button>
        <button type="button" onClick={discard}>Discard</button>
      </>}
      {(busy || state.elapsedMs > 0) && <small>{(state.elapsedMs / 1000).toFixed(1)} s</small>}
    </div>
    {!busy && <details className="ai-developer-hardening-options">
      <summary>Production hardening · {HARDENING_OPTIONS.filter(option => hardening[option.key]).length} of {HARDENING_OPTIONS.length} on</summary>
      {HARDENING_OPTIONS.map(option => <label key={option.key}>
        <input type="checkbox" checked={hardening[option.key]}
          onChange={event => setHardening({ ...hardening, [option.key]: event.target.checked })}/> {option.label}
      </label>)}
      <small className="ai-developer-safety">A step is kept only when every generated test still passes with it.</small>
    </details>}
    {(state.error || applyError) && <p className="ai-builder-error" role="alert">{applyError || state.error}</p>}
    {state.phase !== "idle" && <ol className="ai-developer-timeline" aria-label="Developer progress">
      {timeline.map(item => {
        const Icon = icons[item.status];
        return <li key={item.key} className={`is-${item.status}`}>
          <Icon aria-hidden="true" className={item.status === "running" ? "spin" : undefined}/>
          <div>
            <b>{item.label}</b> <span className="ai-developer-state">{item.status}</span>
            {item.detail && <p>{item.detail}</p>}
            {item.tests && <p>{item.tests.passed} of {item.tests.total} test runs passed{item.tests.complete ? "" : " · incomplete"}</p>}
            {!!item.failures.length && <details open={item.failures.length <= 5}>
              <summary>{item.failures.length} {item.failures.length === 1 ? "failure" : "failures"}</summary>
              <ul>{item.failures.map(failure => <li key={failure.id}>
                <b>{failure.suite ? `${failure.suite} / ${failure.case} (${failure.mode})` : [failure.task, failure.activity].filter(Boolean).join(" / ") || "Project"}</b>
                {failure.field && !failure.suite && <code>{failure.field}</code>} {failure.fault}
                {failure.expected != null && failure.actual != null && !failure.suite &&
                  <small> Expected {String(failure.expected)}, found {String(failure.actual)}.</small>}
              </li>)}</ul>
            </details>}
            {!!item.repairs.length && <details open>
              <summary>{item.repairs.length} {item.repairs.length === 1 ? "repair" : "repairs"}</summary>
              <ul>{item.repairs.map((repair, index) => <li key={index} title={repair.why || undefined}>
                <code>{repair.pattern ?? repair.strategy}</code> {repair.change}</li>)}</ul>
            </details>}
          </div>
        </li>;
      })}
    </ol>}
    {report && <section className="ai-developer-report" aria-label="Developer report">
      {!!(report.quality || report.ledger?.length) && !!state.jobId && <Suspense fallback={<small>Loading the quality report…</small>}>
        <AIDeveloperAutonomy key={state.jobId} jobId={state.jobId} report={report} hasDraft={!!result?.proposal}
          previous={overrides} busy={busy || !!disabled} onReplay={answers => void start(answers)}/>
      </Suspense>}
      {tests && tests.total > 0 && <details open>
        <summary>Final tests · {tests.passed} of {tests.total} passed in Run and Debug</summary>
        <ul>{tests.suites.map(suite => <li key={suite.suite}>{suite.suite} · {suite.passed}/{suite.total}</li>)}</ul>
        {!!tests.failures.length && <ul>{tests.failures.slice(0, 20).map((row, index) =>
          <li key={index}><b>{row.suite} / {row.name} ({row.mode})</b> {row.errors.join("; ")}</li>)}</ul>}
      </details>}
      {!!report.regressions?.length && <details open>
        <summary>{report.regressions.length} regressions in existing tests</summary>
        <ul>{report.regressions.map((row, index) => <li key={index}><b>{row.suite} / {row.name} ({row.mode})</b> {row.errors.join("; ")}</li>)}</ul>
      </details>}
      {!!report.remainingIssues?.length && <details open>
        <summary>{report.remainingIssues.length} remaining issues</summary>
        <ul>{report.remainingIssues.map(issue => <li key={issue}>{issue}</li>)}</ul>
      </details>}
      {!!report.questions?.blocking.length && <details open>
        <summary>Input needed</summary>
        <ul>{report.questions.blocking.map(question => <li key={question}>{question}</li>)}</ul>
      </details>}
      {!!report.changeSummary?.lines.length && <details open>
        <summary>Change summary</summary>
        <ul>{report.changeSummary.lines.map(line => <li key={line}>{line}</li>)}</ul>
      </details>}
      {!!report.environmentSetup?.length && <details>
        <summary>Environment setup before running · {report.environmentSetup.length}</summary>
        <ul>{report.environmentSetup.map(line => <li key={line}>{line}</li>)}</ul>
      </details>}
      {report.plan && <details>
        <summary>Plan and assumptions</summary>
        <ul>{[...(report.plan.flows ?? []), ...(report.plan.contracts ?? [])].map(line => <li key={line}>{line}</li>)}</ul>
        {!!report.assumptions?.length && <><b>Assumptions</b><ul>{report.assumptions.map(line => <li key={line}>{line}</li>)}</ul></>}
        {!!report.questions?.nonBlocking.length && <><b>Open questions</b><ul>{report.questions.nonBlocking.map(line => <li key={line}>{line}</li>)}</ul></>}
        {!!report.plan.testStrategy?.length && <><b>Test strategy</b><ul>{report.plan.testStrategy.map(line => <li key={line}>{line}</li>)}</ul></>}
      </details>}
      {!!report.smoke?.length && <details>
        <summary>Offline smoke runs</summary>
        <ul>{report.smoke.map(row => <li key={row.task}><b>{row.task}</b> · {row.status} · {row.detail}</li>)}</ul>
      </details>}
      {!!report.safety?.length && <small className="ai-developer-safety">{report.safety.join(" ")}</small>}
    </section>}
  </div>;
}
