import { useEffect, useRef, useState } from "react";
import { Lightbulb, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { aiRequestError, readJsonBody } from "./aiRequestErrors";
import {
  criterionLabel, documentFileName, formatCount, formatLatency, INSIGHT_TABS, insightBlocker, insightEndpoint, insightRequestBody,
  type CriteriaResult, type DesignDocument, type EstimateResult, type Explanation, type FixResult, type ImpactResult, type InsightTab,
} from "./aiInsights";
import "./ai-insights.css";

type Props = {
  project: unknown;
  projectId?: string;
  requirement: string;
  environment?: string;
  onClose: () => void;
};

type Results = Partial<{ explain: Explanation; criteria: CriteriaResult; impact: ImpactResult; estimate: EstimateResult; fix: FixResult; document: DesignDocument }>;

/** Project insights for AI Build: deterministic, offline, and computed from a credential-free copy of the project. */
export default function AIInsightsDialog({ project, projectId, requirement, environment, onClose }: Props) {
  const [tab, setTab] = useState<InsightTab>("explain");
  const [results, setResults] = useState<Results>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [field, setField] = useState("");
  const [fault, setFault] = useState("");
  const [useRecentLogs, setUseRecentLogs] = useState(!!projectId);
  const [volume, setVolume] = useState(10000);
  const [criteriaText, setCriteriaText] = useState(requirement);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const inputs = { requirement: criteriaText, field, fault, useRecentLogs, messagesPerDay: volume, environment };
  const blocker = insightBlocker(tab, inputs, !!project, !!projectId);

  const run = async (which: InsightTab = tab) => {
    if (insightBlocker(which, inputs, !!project, !!projectId)) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(insightEndpoint[which], {
        method: "POST", headers: { "content-type": "application/json" }, signal: controller.signal,
        body: JSON.stringify(insightRequestBody(which, project, projectId, inputs)),
      });
      const body = await readJsonBody(response);
      if (!response.ok || !body) throw new Error(aiRequestError(response.status, body, "The insight could not be computed."));
      if (!controller.signal.aborted) setResults(previous => ({ ...previous, [which]: body }));
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "The insight could not be computed.");
    } finally {
      if (request.current === controller) { request.current = null; setBusy(false); }
    }
  };

  // The explanation is the landing view: compute it once when the dialog opens.
  useEffect(() => { void run("explain"); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const choose = (next: InsightTab) => {
    request.current?.abort();
    setBusy(false);
    setError("");
    setTab(next);
  };

  const download = () => {
    const document_ = results.document;
    if (!document_) return;
    const url = URL.createObjectURL(new Blob([document_.markdown], { type: "text/markdown;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = documentFileName(document_.filename);
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  };

  const current = INSIGHT_TABS.find(item => item.id === tab)!;
  const actionLabel = tab === "explain" ? "Explain again" : tab === "document" ? "Generate document" : tab === "fix" ? "Suggest fixes" :
    tab === "impact" ? "Analyse impact" : tab === "estimate" ? "Estimate" : "Trace criteria";
  return <ModalLayer onEscape={onClose}>
    <div className="runtime-modal ai-insights-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-insights-title">
      <header>
        <span><Lightbulb aria-hidden="true"/><b id="ai-insights-title">Project insights</b></span>
        <button type="button" onClick={onClose} aria-label="Close project insights"><X aria-hidden="true"/></button>
      </header>
      <nav className="ai-insights-tabs" role="tablist" aria-label="Insight">
        {INSIGHT_TABS.map(item => <button key={item.id} type="button" role="tab" aria-selected={tab === item.id}
          onClick={() => choose(item.id)}>{item.label}</button>)}
      </nav>
      <main className="ai-insights-body" role="tabpanel" aria-label={current.label}>
        <p className="ai-insights-hint">{current.hint} Computed locally: nothing is sent to an AI provider and no secret is shown.</p>
        <div className="ai-insights-form">
          {(tab === "criteria" || tab === "document") && <label>Requirement
            <textarea rows={3} value={criteriaText} maxLength={20000} onChange={event => setCriteriaText(event.target.value)}
              placeholder="Paste the requirement this project implements"/>
          </label>}
          {tab === "impact" && <label>Field
            <input value={field} maxLength={300} placeholder="customer.id" onChange={event => setField(event.target.value)}
              onKeyDown={event => { if (event.key === "Enter") void run(); }}/>
          </label>}
          {(tab === "estimate" || tab === "document") && <label>Messages per day (event and listener flows)
            <input type="number" min={0} max={1000000000} step={1000} value={volume}
              onChange={event => setVolume(Number(event.target.value))}/>
          </label>}
          {tab === "fix" && <>
            <label>Fault message or log excerpt
              <textarea rows={4} value={fault} maxLength={50000} onChange={event => setFault(event.target.value)}
                placeholder="Paste the fault from Run, Debug or the deployment log"/>
            </label>
            <label className="ai-insights-check">
              <input type="checkbox" checked={useRecentLogs && !!projectId} disabled={!projectId}
                onChange={event => setUseRecentLogs(event.target.checked)}/>
              Use the latest {environment || "local"} run logs{projectId ? "" : " (save the project first)"}
            </label>
          </>}
          <div className="ai-insights-actions">
            <button type="button" className="primary" disabled={busy || !!blocker} onClick={() => void run()}>
              {busy ? "Working…" : actionLabel}</button>
            {tab === "document" && results.document && <button type="button" onClick={download}>Download Markdown</button>}
            {blocker && <small>{blocker}</small>}
          </div>
        </div>
        {error && <p className="ai-builder-error" role="alert">{error}</p>}
        <section className="ai-insights-result" aria-live="polite" aria-busy={busy}>
          {tab === "explain" && results.explain && <ExplainView value={results.explain}/>}
          {tab === "criteria" && results.criteria && <CriteriaView value={results.criteria}/>}
          {tab === "impact" && results.impact && <ImpactView value={results.impact}/>}
          {tab === "estimate" && results.estimate && <EstimateView value={results.estimate}/>}
          {tab === "fix" && results.fix && <FixView value={results.fix}/>}
          {tab === "document" && results.document && <pre className="ai-insights-markdown" tabIndex={0}
            aria-label="Design document preview">{results.document.markdown}</pre>}
        </section>
      </main>
      <footer>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </div>
  </ModalLayer>;
}

function ExplainView({ value }: { value: Explanation }) {
  return <>
    <p className="ai-insights-summary">{value.summary}</p>
    {value.tasks.map(task => <details key={task.name} open={value.tasks.length <= 3 || task.kind === "starter"}>
      <summary><b>{task.name}</b> · {task.trigger}</summary>
      {task.steps.length ? <ol>{task.steps.map((step, index) => <li key={index}>{step}</li>)}</ol> : <p>No processing steps.</p>}
      {!!task.branches.length && <><b>Branches</b><ul>{task.branches.map((line, index) => <li key={index}>{line}</li>)}</ul></>}
      {!!task.errorHandling.length && <><b>Error handling</b><ul>{task.errorHandling.map((line, index) => <li key={index}>{line}</li>)}</ul></>}
    </details>)}
    {!!value.properties.length && <details><summary>Environment properties · {value.properties.length}</summary>
      <ul>{value.properties.map(name => <li key={name}><code>{name}</code></li>)}</ul></details>}
  </>;
}

function CriteriaView({ value }: { value: CriteriaResult }) {
  return <>
    <p className="ai-insights-summary">{value.summary}</p>
    {!!value.criteria.length && <div className="ai-insights-table" tabIndex={0} role="region" aria-label="Acceptance criteria">
      <table>
        <thead><tr><th scope="col">ID</th><th scope="col">Criterion</th><th scope="col">Status</th><th scope="col">Covered by</th></tr></thead>
        <tbody>{value.criteria.map(row => <tr key={row.id}>
          <td><code>{row.id}</code></td><td>{row.criterion}</td>
          <td><span className={`ai-insights-status is-${row.status}`}>{criterionLabel[row.status]}</span></td>
          <td>{row.activities.length ? row.activities.join("; ") : "—"}
            {!!row.tests.length && <small> · tests: {row.tests.slice(0, 3).join("; ")}{row.tests.length > 3 ? ` (+${row.tests.length - 3})` : ""}</small>}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </>;
}

function ImpactView({ value }: { value: ImpactResult }) {
  return <>
    <p className="ai-insights-summary">{value.summary} <span className={`ai-insights-risk is-${value.risk}`}>Risk: {value.risk}</span></p>
    {!!value.advice.length && <ul>{value.advice.map(line => <li key={line}>{line}</li>)}</ul>}
    {!!value.references.length && <div className="ai-insights-table" tabIndex={0} role="region" aria-label="Field references">
      <table>
        <thead><tr><th scope="col">Task</th><th scope="col">Where</th><th scope="col">Kind</th><th scope="col">Text</th></tr></thead>
        <tbody>{value.references.map((row, index) => <tr key={index}>
          <td>{row.task ?? "Project"}</td><td>{row.activity}<small> · {row.where}</small></td><td>{row.kind}</td><td><code>{row.text}</code></td>
        </tr>)}</tbody>
      </table>
    </div>}
    {!!value.tests.length && <details><summary>{value.tests.length} test cases use the field</summary>
      <ul>{value.tests.map(name => <li key={name}>{name}</li>)}</ul></details>}
  </>;
}

function EstimateView({ value }: { value: EstimateResult }) {
  if (!value.flows.length) return <p className="ai-insights-summary">No starter task runs connector activities.</p>;
  return <>
    <div className="ai-insights-table" tabIndex={0} role="region" aria-label="Volume and latency estimate">
      <table>
        <thead><tr><th scope="col">Task</th><th scope="col">Runs/day</th><th scope="col">Calls/run</th><th scope="col">Calls/day</th>
          <th scope="col">Typical</th><th scope="col">Worst case</th></tr></thead>
        <tbody>{value.flows.map(flow => <tr key={flow.task}>
          <td><b>{flow.task}</b><small> · {flow.connectors.join(", ") || "no connectors"}</small></td>
          <td>{formatCount(flow.runsPerDay)}{flow.basis && <small> · {flow.basis}</small>}</td>
          <td>{flow.connectorCallsPerRun}</td><td>{formatCount(flow.connectorCallsPerDay)}</td>
          <td>{formatLatency(flow.typicalLatencyMs)}</td><td>{formatLatency(flow.worstCaseLatencyMs)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <ul className="ai-insights-notes">{value.notes.map(note => <li key={note}>{note}</li>)}</ul>
  </>;
}

function FixView({ value }: { value: FixResult }) {
  return <>
    <p className="ai-insights-summary">{value.summary}{value.activity ? ` Failing activity: ${value.activity}.` : ""}</p>
    {value.suggestions.map(item => <details key={item.id} open>
      <summary><b>{item.cause}</b>{item.transient && <small> · transient</small>}{item.activity && <small> · {item.activity}</small>}</summary>
      <ol>{item.steps.map((step, index) => <li key={index}>{step}</li>)}</ol>
    </details>)}
  </>;
}
