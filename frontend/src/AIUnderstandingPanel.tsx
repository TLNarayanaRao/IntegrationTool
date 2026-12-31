// "Explain my understanding" for AI Build: review and correct the interpretation, answer
// clarifying questions, refine with follow-up instructions and build from the result.
// Loaded on demand from the AI Build dialog.
import { useEffect, useRef, useState } from "react";
import { BookOpen, CircleHelp, LoaderCircle, Plus, Trash2, WandSparkles } from "lucide-react";
import { aiRequestError, readJsonBody } from "./aiRequestErrors";
import {
  ERROR_ACTIONS, RULE_OPERATORS, TRIGGERS, confidenceLabel, cronIsValid, editUnderstanding, endpointLabel,
  mappingSummary, openAnswers, parseRuleValue, understandingProblems, valueText,
  type RuleOp, type UnderstandResponse, type Understanding, type UnderstandingEdit, type UnderstoodEndpoint, type UnderstoodRule,
} from "./aiUnderstanding";
import "./ai-developer.css";

type Props = {
  requirement: string;
  projectId?: string;
  disabled?: boolean;
  /** Names the attached design files and their roles; a change means the interpretation is out of date. */
  filesKey?: string;
  /** The attached workbook and schemas, in the shape the build endpoints accept. */
  collectInputs?: () => Promise<Record<string, unknown>>;
  /** A built proposal goes through the dialog's normal preview and apply path. */
  onBuilt: (proposal: any) => void;
  onBusyChange?: (busy: boolean) => void;
  /** Each new value builds again from the current interpretation. */
  rebuild?: number;
};

/** The text stays as typed until the field is left: "1." or "New " is not the final value yet. */
function RuleValue({ rule, disabled, change }: { rule: UnderstoodRule; disabled: boolean; change: (value: unknown) => void }) {
  const [typed, setTyped] = useState<string | null>(null);
  return <input value={typed ?? valueText(rule.value)} disabled={disabled} maxLength={300} onBlur={() => setTyped(null)}
    onChange={event => { const text = event.target.value; setTyped(text); change(parseRuleValue(rule.op, text)); }}/>;
}

const DETAIL_KEYS = ["topic", "queue", "table", "bucket", "path", "url"] as const;

async function post(url: string, body: unknown, signal: AbortSignal, fallback: string) {
  const response = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal });
  const result = await readJsonBody(response);
  if (!response.ok || !result) throw new Error(aiRequestError(response.status, result, fallback));
  return result;
}

export default function AIUnderstandingPanel({ requirement, projectId, disabled, filesKey = "", collectInputs, onBuilt, onBusyChange, rebuild = 0 }: Props) {
  const [state, setState] = useState<UnderstandResponse | null>(null);
  const [draft, setDraft] = useState<Understanding | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [instruction, setInstruction] = useState("");
  const [lastProposal, setLastProposal] = useState<unknown>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [changes, setChanges] = useState<string[]>([]);
  const [readFiles, setReadFiles] = useState("");
  const [impact, setImpact] = useState<UnderstandResponse["impact"]>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => onBusyChange?.(!!busy), [busy, onBusyChange]);

  const run = async (label: string, action: (signal: AbortSignal) => Promise<void>) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(label);
    setError("");
    try {
      await action(controller.signal);
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "AI Build could not complete the request.");
    } finally {
      if (!controller.signal.aborted) setBusy("");
    }
  };
  const files = async () => ({ project_id: projectId, ...(collectInputs ? await collectInputs() : {}) });
  const accept = (result: UnderstandResponse) => {
    setState(result);
    setReadFiles(filesKey);
    setDraft(result.understanding);
    setAnswers({});
  };
  const explain = () => run("Reading the requirement…", async signal => {
    accept(await post("/api/ai/understand", { requirement: requirement.trim(), ...await files() }, signal, "AI Build could not read the requirement."));
    setChanges([]);
    setImpact(undefined);
    setLastProposal(null);
  });
  const answer = () => draft && run("Applying your answers…", async signal => {
    accept(await post("/api/ai/understand/answer", { understanding: draft, answers: openAnswers(draft.openQuestions, answers), ...await files() }, signal,
      "AI Build could not apply the answers."));
  });
  const refine = () => draft && instruction.trim() && run("Applying the change…", async signal => {
    const result: UnderstandResponse = await post("/api/ai/understand/refine", {
      understanding: draft, instruction: instruction.trim(), rebuild: !!lastProposal, proposal: lastProposal ?? undefined, ...await files(),
    }, signal, "AI Build could not apply the change.");
    accept(result);
    setChanges(result.changes ?? []);
    setImpact(result.impact);
    setInstruction("");
    if (result.proposal) {
      setLastProposal(result.proposal);
      onBuilt(result.proposal);
    }
  });
  const build = () => draft && run("Building and verifying…", async signal => {
    const proposal = await post("/api/ai/understand/build", { understanding: draft, answers: openAnswers(draft.openQuestions, answers),
      ...await files() }, signal, "AI Build could not build from this understanding.");
    setLastProposal(proposal);
    onBuilt(proposal);
  });
  const buildAgain = useRef(build);
  buildAgain.current = build;
  useEffect(() => { if (rebuild) void buildAgain.current(); }, [rebuild]);
  const edit = (change: UnderstandingEdit) => draft && setDraft(editUnderstanding(draft, change));
  const problems = draft ? understandingProblems(draft) : [];
  const systems = state?.systems ?? [];
  const mapping = state?.mapping;
  const mappingText = draft ? mappingSummary(draft, mapping) : "";
  const locked = !!busy || !!disabled;

  const endpointRows = (list: "sources" | "destinations", title: string) => draft && <fieldset className="ai-understanding-block">
    <legend>{title}</legend>
    {!draft[list].length && <p className="ai-understanding-muted">None identified.</p>}
    {draft[list].map((endpoint, index) => <div className="ai-understanding-endpoint" key={`${list}-${index}`}>
      <label>System
        <select value={endpoint.system} disabled={locked} onChange={event => edit({ type: "set-endpoint", list, index,
          endpoint: { ...endpoint, system: event.target.value, details: {} } })}>
          {systems.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>
      </label>
      {DETAIL_KEYS.map(key => <label key={key}>{key[0].toUpperCase() + key.slice(1)}
        <input value={endpoint.details?.[key] ?? ""} disabled={locked} maxLength={300}
          onChange={event => edit({ type: "set-endpoint", list, index,
            endpoint: { ...endpoint, details: { ...endpoint.details, [key]: event.target.value || undefined } } as UnderstoodEndpoint })}/>
      </label>)}
      <button type="button" className="ai-understanding-icon" disabled={locked} aria-label={`Remove ${endpointLabel(endpoint, systems)}`}
        onClick={() => edit({ type: "remove-endpoint", list, index })}><Trash2/></button>
    </div>)}
    <label className="ai-understanding-add">Add
      <select value="" disabled={locked} onChange={event => event.target.value && edit({ type: "add-endpoint", list, system: event.target.value })}>
        <option value="">Choose a system…</option>
        {systems.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
      </select>
    </label>
  </fieldset>;

  return <div className="ai-developer ai-understanding">
    <header>
      <span><BookOpen/><b>Explain my understanding</b></span>
      {state && <small>{confidenceLabel(draft?.confidence)}{state.understanding.provider === "openai" ? " · model-assisted" : " · local"}</small>}
    </header>
    <p className="ai-developer-intro">AI Build shows how it reads the requirement. Correct anything that is wrong, answer the open questions, then build. The build follows this interpretation, not the raw text.</p>
    <div className="ai-developer-actions">
      <button type="button" className={state ? "" : "primary"} disabled={locked || requirement.trim().length < 3} onClick={explain}>
        <BookOpen size={15}/> {state ? "Read the requirement again" : "Explain my understanding"}</button>
      {busy && <small role="status"><LoaderCircle className="spin" size={14}/> {busy}</small>}
      {busy && <button type="button" onClick={() => { request.current?.abort(); setBusy(""); }}>Stop</button>}
    </div>
    {disabled && !busy && <p className="ai-understanding-muted">Enter the project name to continue.</p>}
    {error && <p className="ai-builder-error" role="alert">{error}</p>}
    {state && readFiles !== filesKey && <p className="ai-understanding-stale" role="status">The design files changed. Select <b>Read the requirement again</b> to see their mappings.</p>}
    {state && draft && <>
      <p className="ai-understanding-summary"><b>{state.summary}</b></p>
      {!!draft.corrections?.length && <p className="ai-understanding-muted">Read as: {draft.corrections.map(item => `“${item.from}” → ${item.to}`).join(", ")}</p>}
      {!!draft.openQuestions.length && <fieldset className="ai-understanding-block ai-understanding-questions">
        <legend><CircleHelp size={14}/> Questions before building</legend>
        {draft.openQuestions.map(question => <div key={question.id} className="ai-understanding-question">
          <p>{question.question}</p>
          <div className="ai-understanding-suggestions">
            {question.suggestions.map(suggestion => <button type="button" key={suggestion} disabled={locked}
              aria-pressed={answers[question.id] === suggestion}
              onClick={() => setAnswers(current => ({ ...current, [question.id]: suggestion }))}>{suggestion}</button>)}
          </div>
          <label>Your answer
            <input value={answers[question.id] ?? ""} disabled={locked} maxLength={300}
              onChange={event => setAnswers(current => ({ ...current, [question.id]: event.target.value }))}/>
          </label>
        </div>)}
        <div className="ai-developer-actions">
          <button type="button" disabled={locked || !Object.keys(openAnswers(draft.openQuestions, answers)).length} onClick={answer}>Apply answers</button>
        </div>
      </fieldset>}
      {endpointRows("sources", "Sources")}
      {endpointRows("destinations", "Destinations")}
      <fieldset className="ai-understanding-block">
        <legend>Trigger</legend>
        <div className="ai-understanding-row">
          <label>Starts when
            <select value={draft.trigger.type} disabled={locked}
              onChange={event => edit({ type: "set-trigger", trigger: { ...draft.trigger, type: event.target.value as Understanding["trigger"]["type"] } })}>
              {TRIGGERS.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </label>
          {draft.trigger.type === "schedule" && <label>Cron (minute hour day month weekday)
            <input value={draft.trigger.cron ?? ""} disabled={locked} maxLength={80} aria-invalid={!!draft.trigger.cron && !cronIsValid(draft.trigger.cron)}
              onChange={event => edit({ type: "set-trigger", trigger: { ...draft.trigger, cron: event.target.value, intervalSeconds: undefined } })}/>
          </label>}
        </div>
        <p className="ai-understanding-muted">{draft.trigger.description}</p>
      </fieldset>
      <fieldset className="ai-understanding-block" data-ai-step="understanding-rules">
        <legend>Rules and conditions</legend>
        {!!mapping?.sourceFields?.length && <datalist id="ai-understanding-source-fields">{mapping.sourceFields.map(field => <option key={field} value={field}/>)}</datalist>}
        {!draft.rules.length && <p className="ai-understanding-muted">No filters or validations.</p>}
        {draft.rules.map((rule, index) => <div className="ai-understanding-row" key={`rule-${index}`}>
          <label>Kind
            <select value={rule.kind} disabled={locked} onChange={event => edit({ type: "set-rule", index, rule: { ...rule, kind: event.target.value as "filter" | "validate" } })}>
              <option value="filter">Keep when</option><option value="validate">Reject unless</option>
            </select>
          </label>
          <label>Field<input value={rule.field} disabled={locked} maxLength={120} list="ai-understanding-source-fields"
            onChange={event => edit({ type: "set-rule", index, rule: { ...rule, field: event.target.value } })}/></label>
          <label>Operator
            <select value={rule.op} disabled={locked} onChange={event => {
              const op = event.target.value as RuleOp;
              edit({ type: "set-rule", index, rule: { ...rule, op, value: parseRuleValue(op, valueText(rule.value)) } });
            }}>{RULE_OPERATORS.map(op => <option key={op} value={op}>{op}</option>)}</select>
          </label>
          {rule.op !== "exists" && rule.op !== "not exists" && <label>Value<RuleValue rule={rule} disabled={locked} change={value => edit({ type: "set-rule", index, rule: { ...rule, value } })}/></label>}
          <button type="button" className="ai-understanding-icon" disabled={locked} aria-label={`Remove rule ${index + 1}`}
            onClick={() => edit({ type: "remove-rule", index })}><Trash2/></button>
        </div>)}
        <button type="button" className="ai-understanding-link" disabled={locked} onClick={() => edit({ type: "add-rule" })}><Plus size={14}/> Add rule</button>
      </fieldset>
      <fieldset className="ai-understanding-block">
        <legend>Transformation and field mappings</legend>
        {mappingText && <p className="ai-understanding-muted">{mappingText}</p>}
        {mapping?.error && <p className="ai-builder-error" role="alert">{mapping.error}</p>}
        {!!mapping?.rows?.length && <div className="ai-understanding-table"><table>
          <thead><tr><th scope="col">Source field</th><th scope="col">Target field</th><th scope="col">Rule</th></tr></thead>
          <tbody>{mapping.rows.map(row => <tr key={row.target}><td>{row.source}</td><td>{row.target}</td><td>{row.rule}</td></tr>)}</tbody>
        </table></div>}
        {!!mapping?.rows && (mapping.total ?? 0) > mapping.rows.length && <p className="ai-understanding-muted">And {mapping.total! - mapping.rows.length} more.</p>}
        {Object.entries(mapping?.workbookRules ?? {}).map(([stage, count]) => <p key={stage} className="ai-understanding-muted">{stage} worksheet · {count} {count === 1 ? "rule" : "rules"}</p>)}
        {[...(mapping?.findings ?? []), ...(mapping?.notes ?? [])].map(note => <p key={note} className="ai-understanding-muted">{note}</p>)}
        {draft.mappings.map((mapping, index) => <div className="ai-understanding-row" key={`map-${index}`}>
          <label>Source field<input value={mapping.source} disabled={locked} maxLength={120}
            onChange={event => edit({ type: "set-mapping", index, mapping: { ...mapping, source: event.target.value } })}/></label>
          <label>Target field<input value={mapping.target} disabled={locked} maxLength={120}
            onChange={event => edit({ type: "set-mapping", index, mapping: { ...mapping, target: event.target.value } })}/></label>
          <label>Transform<input value={mapping.transform ?? ""} disabled={locked} maxLength={80} placeholder="uppercase, date:yyyyMMdd, default:N/A"
            onChange={event => edit({ type: "set-mapping", index, mapping: { ...mapping, transform: event.target.value || null } })}/></label>
          <button type="button" className="ai-understanding-icon" disabled={locked} aria-label={`Remove mapping ${index + 1}`}
            onClick={() => edit({ type: "remove-mapping", index })}><Trash2/></button>
        </div>)}
        <button type="button" className="ai-understanding-link" disabled={locked} onClick={() => edit({ type: "add-mapping" })}><Plus size={14}/> Add mapping</button>
      </fieldset>
      <fieldset className="ai-understanding-block">
        <legend>Errors and retries</legend>
        <div className="ai-understanding-checks">
          {ERROR_ACTIONS.map(action => <label key={action.id}><input type="checkbox" disabled={locked} checked={draft.onError.includes(action.id)}
            onChange={() => edit({ type: "toggle-error", action: action.id })}/> <span>{action.label}</span></label>)}
        </div>
        <div className="ai-understanding-row">
          {draft.onError.includes("email") && <label>Failure email<input type="email" value={draft.errorDetails.email ?? ""} disabled={locked} maxLength={200}
            onChange={event => edit({ type: "set-error-detail", key: "email", value: event.target.value })}/></label>}
          {draft.onError.includes("dead_letter") && <label>Dead-letter topic or queue<input value={draft.errorDetails.deadLetter ?? ""} disabled={locked} maxLength={200}
            onChange={event => edit({ type: "set-error-detail", key: "deadLetter", value: event.target.value })}/></label>}
          <label>Retries<input type="number" min={0} max={10} value={draft.retry?.count ?? 0} disabled={locked}
            onChange={event => {
              const count = Math.max(0, Math.min(10, Number(event.target.value) || 0));
              edit({ type: "set-retry", retry: count ? { on: [], notOn: [], ...draft.retry, count } : null });
            }}/></label>
          {!!draft.retry && <label>Every (seconds)<input type="number" min={1} max={3600} value={draft.retry.intervalSeconds ?? 5} disabled={locked}
            onChange={event => edit({ type: "set-retry", retry: { ...draft.retry!, intervalSeconds: Math.max(1, Math.min(3600, Number(event.target.value) || 5)) } })}/></label>}
        </div>
      </fieldset>
      {!!draft.assumptions.length && <details>
        <summary>Assumptions · {draft.assumptions.length}</summary>
        <ul>{draft.assumptions.map(item => <li key={item}>{item}</li>)}</ul>
      </details>}
      {!!state.samples.cases.length && <details>
        <summary>Generated sample data · {state.samples.cases.length} cases</summary>
        <p className="ai-understanding-muted">The build verifies each case against the generated rules.</p>
        <ul>{state.samples.cases.map(item => <li key={item.name}><b>{item.name}</b> · expected {item.expected}
          <pre>{JSON.stringify(item.document, null, 2)}</pre></li>)}</ul>
      </details>}
      <details>
        <summary>What AI Build will generate</summary>
        <pre className="ai-understanding-compiled">{state.compiledRequirement}</pre>
        {!!state.buildNotes.length && <ul>{state.buildNotes.map(note => <li key={note}>{note}</li>)}</ul>}
      </details>
      {!!problems.length && <ul className="ai-understanding-problems" role="alert">{problems.map(problem => <li key={problem}>{problem}</li>)}</ul>}
      <div className="ai-developer-actions">
        <button type="button" className="primary" disabled={locked || !!problems.length}
          title={draft.openQuestions.length ? "Answer the open questions first" : undefined} onClick={build}>
          <WandSparkles size={15}/> Build from this understanding</button>
      </div>
      <fieldset className="ai-understanding-block">
        <legend>Refine with a follow-up instruction</legend>
        <div className="ai-understanding-refine">
          <input value={instruction} disabled={locked} maxLength={2000} aria-label="Follow-up instruction"
            placeholder="also send failures to ops@example.com · change the schedule to hourly · add a filter for country = US"
            onChange={event => setInstruction(event.target.value)} onKeyDown={event => { if (event.key === "Enter") void refine(); }}/>
          <button type="button" disabled={locked || instruction.trim().length < 2} onClick={() => void refine()}>Apply</button>
        </div>
        {!!lastProposal && <small className="ai-understanding-muted">The current draft is rebuilt with the change.</small>}
        {!!changes.length && <ul>{changes.map(change => <li key={change}>{change}</li>)}</ul>}
        {impact && <p className="ai-understanding-muted">Draft impact · {impact.added.length} added · {impact.removed.length} removed · {impact.changed.length} changed · {impact.unchanged} unchanged
          {!!impact.added.length && <> · added: {impact.added.join(", ")}</>}</p>}
        {state.rebuildSkipped && <p className="ai-understanding-muted">{state.rebuildSkipped}</p>}
      </fieldset>
    </>}
  </div>;
}
