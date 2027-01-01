import { useEffect, useMemo, useRef, useState } from "react";
import { Bug } from "lucide-react";
import { breakpointKey, type DebugBreakpointRule } from "./debugBreakpoints";
import { parseErrorTypes } from "./debugProfileStore";
import { SharedVariableIcon, TaskVariableIcon } from "./VariableIcons";
import DebugActivityTree from "./DebugActivityTree";
import DebugInputCases from "./DebugInputCases";
import DebugPayloadEditor from "./DebugPayloadEditor";
import ModalLayer from "./ModalLayer";
import { parseInputJson } from "./subtaskInput";
import type { Task } from "./main";

type Node = Task["activities"][number];

export default function DebugToolsDialog({ state, tasks, activities, rules, watches, pauseOnError, pauseErrorTypes = [], act, onApply, onClose, onDownload, offline = false, initialSection = 5 }: any) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const section = dialogRef.current?.querySelectorAll<HTMLElement>(".debug-tool-section")[initialSection];
    section?.scrollIntoView({ block: "start" });
    section?.querySelector<HTMLElement>("input, textarea, select")?.focus({ preventScroll: true });
  }, [initialSection]);
  const [ruleDraft, setRuleDraft] = useState<DebugBreakpointRule[]>(rules);
  const hitCounts = useMemo(() => new Map<string, number>((state.breakpointHits || []).map(
    (hit: Pick<DebugBreakpointRule, 'task_id' | 'activity_id' | 'phase'> & { count: number }) => [breakpointKey(hit), hit.count])), [state.breakpointHits]);
  const patchRule = (key: string, patch: Partial<DebugBreakpointRule>) => setRuleDraft(current => current.map(rule => breakpointKey(rule) === key ? { ...rule, ...patch } : rule));
  const [watchText, setWatchText] = useState((watches || []).join("\n"));
  const [pauseDraft, setPauseDraft] = useState(!!pauseOnError);
  const [errorTypesText, setErrorTypesText] = useState((pauseErrorTypes as string[]).join(", "));
  const [expression, setExpression] = useState("${last}");
  const [editPath, setEditPath] = useState("vars.value");
  const [editValue, setEditValue] = useState("");
  const parsedWatches = watchText.split(/\r?\n/).map((item: string) => item.trim()).filter(Boolean);
  const apply = async () => {
    setToolError(""); setToolMessage("");
    if (ruleDraft.some(rule => !Number.isInteger(rule.every) || rule.every < 1 || rule.every > 1000000)) {
      setToolError("Choose a whole number from 1 to 1,000,000 for Every N matches.");
      return;
    }
    const next = { rules: ruleDraft, watches: parsedWatches, pauseOnError: pauseDraft, pauseErrorTypes: parseErrorTypes(errorTypesText) };
    setToolBusy(true);
    try {
      if (offline || await act("configure", { breakpoint_rules: next.rules, watches: next.watches, pause_on_error: next.pauseOnError, pause_on_unhandled: next.pauseOnError, pause_error_types: next.pauseErrorTypes })) {
        onApply(next);
        setToolMessage("Debugger settings applied.");
      } else setToolError("The debugger could not apply these settings.");
    } finally { setToolBusy(false); }
  };
  const setRuntimeValue = async () => {
    let value: any = editValue;
    // Text that is not JSON is the value itself. Long numbers keep every digit.
    try { JSON.parse(editValue); value = null; } catch {}
    if (value === null) try { value = parseInputJson(editValue); } catch (error: any) { setToolError(error.message); return; }
    await runTool("set_value", { path: editPath, value });
  };
  const [testActivity, setTestActivity] = useState(state.currentActivityId || activities[0]?.id || "");
  const [testTask, setTestTask] = useState(state.currentTaskId || tasks[0]?.id || "");
  const drafts = useRef<Record<string, any>>({});
  const [testInput, setTestInput] = useState(JSON.stringify(state.variables?.last ?? {}, null, 2));
  const [testFields, setTestFields] = useState("{}");
  const [payloadFormat, setPayloadFormat] = useState("json");
  const [assertion, setAssertion] = useState("");
  const [testTimeout, setTestTimeout] = useState("10");
  const [toolError, setToolError] = useState("");
  const [toolMessage, setToolMessage] = useState("");
  const [toolBusy, setToolBusy] = useState(false);
  const selectedProcess = tasks.find((item: any) => item.id === testTask);
  const entryCandidates = selectedProcess?.activities.filter((item: any) => !selectedProcess.transitions.some((edge: any) => edge.target === item.id)) || [];
  const entryActivity = selectedProcess?.activities.find((item: any) => item.type === "start") || (entryCandidates.length === 1 ? entryCandidates[0] : null);
  const selectedTestActivity = selectedProcess?.activities.find((item: any) => item.id === testActivity) || (!testActivity ? entryActivity : null);
  const selectTestTarget = (taskId: string, activityId: string) => {
    drafts.current[JSON.stringify([testTask, testActivity])] = { testInput, testFields, payloadFormat, assertion, testTimeout };
    const draft = drafts.current[JSON.stringify([taskId, activityId])];
    setTestTask(taskId); setTestActivity(activityId);
    setTestInput(draft?.testInput ?? "{}"); setTestFields(draft?.testFields ?? "{}");
    setPayloadFormat(draft?.payloadFormat ?? "json"); setAssertion(draft?.assertion ?? "");
    setTestTimeout(draft?.testTimeout ?? "10");
    setToolError(""); setToolMessage("");
  };
  const runTool = async (action: string, options: Record<string, any>) => {
    setToolError(""); setToolMessage(""); setToolBusy(true);
    try {
      const result = await act(action, options);
      if (!result) throw new Error("Debugger action failed. Close this dialog to see the debugger message.");
      if (action === "test_activity" && ["failed", "assertion_failed"].includes(result.lastActivityTest?.status)) throw new Error(result.lastActivityTest.error || "Output assertion failed. See the test result below.");
      setToolMessage(action === "set_value" || action === "load_task_input" ? "Value updated. Check Live Variables below." : "Debugger action completed.");
    } catch (error: any) { setToolError(error.message || "Debugger action failed"); }
    finally { setToolBusy(false); }
  };
  const test = (action: string) => {
    try {
      const fields = parseInputJson(testFields);
      if (!fields || Array.isArray(fields) || typeof fields !== "object") throw new Error("Field overrides must be a JSON object.");
      if (!selectedTestActivity) throw new Error("Select an activity in this process before testing.");
      const timeout = Number(testTimeout);
      if (action === "test_activity" && (timeout < 0.1 || timeout > 60 || !Number.isFinite(timeout))) throw new Error("Choose a timeout between 0.1 and 60 seconds.");
      void runTool(action, { task_id: testTask, activity_id: selectedTestActivity.id, value: payloadFormat === "text" ? testInput : parseInputJson(testInput), fields, assertion,
        ...(action === "test_activity" ? { timeout_seconds: timeout } : {}) });
    } catch (error: any) { setToolError(error.message || "Check the activity test inputs."); }
  };
  const formatted = (value: any) => value === undefined ? "(not available)" : JSON.stringify(value, null, 2);
  return <ModalLayer className="modal-backdrop" onEscape={onClose} onMouseDown={(event) => event.target === event.currentTarget && onClose()}><div ref={dialogRef} role="dialog" aria-modal="true" aria-label={offline ? "Debug Breakpoints" : "Debug and Activity Testing"} className={`runtime-modal debug-tools-dialog${offline ? ' debug-settings-only' : ''}`}>
    <header><span><Bug/><span><b>{offline ? "Debug Breakpoints" : "Debug & Activity Testing"}</b>{!offline && <small>Preview mapped inputs, test one activity, or supply a mock result</small>}</span></span><button aria-label="Close debug tools" onClick={onClose}>×</button></header>
    <main>
      <section className="debug-tool-section"><h3>BREAKPOINTS AND LOGPOINTS</h3>
        <label className="debug-check"><input type="checkbox" checked={pauseDraft} onChange={(event) => setPauseDraft(event.target.checked)}/> Pause when an activity throws an error, including an error nothing catches</label>
        <label className="debug-breakpoint-expression">Pause only on these error types or codes<input value={errorTypesText} disabled={!pauseDraft} maxLength={4000}
          placeholder="All errors · e.g. HTTP_ERROR, Timeout, ORDER_001" onChange={event => setErrorTypesText(event.target.value)}/></label>
        {!!state.lastException?.type && pauseDraft && <button type="button" onClick={() => setErrorTypesText(current =>
          parseErrorTypes(`${current},${state.lastException.type}`).join(", "))}>Add last error type ({state.lastException.type})</button>}
        {ruleDraft.length ? ruleDraft.map(rule => {
          const key = breakpointKey(rule);
          const owner = tasks.find((item: Task) => item.id === rule.task_id);
          const activity = owner?.activities.find((item: Node) => item.id === rule.activity_id);
          const count = hitCounts.get(key) || 0;
          return <fieldset key={key} className="debug-breakpoint-rule"><legend>{owner?.name || rule.task_id} / {activity?.name || rule.activity_id} · {rule.phase === 'before' ? 'Before' : 'After'}</legend>
            <label>Action<select value={rule.mode} onChange={event => patchRule(key, { mode: event.target.value as DebugBreakpointRule['mode'] })}><option value="pause">Pause</option><option value="log">Log only</option></select></label>
            <label>Every N matches<input type="number" min="1" max="1000000" step="1" value={rule.every || ""} onChange={event => patchRule(key, { every: Number(event.target.value) })}/></label>
            <label className="debug-breakpoint-expression">Condition<input value={rule.condition} maxLength={4096} placeholder="Optional, e.g. ${last.amount} > 100" onChange={event => patchRule(key, { condition: event.target.value })}/></label>
            {rule.mode === 'log' && <label className="debug-breakpoint-expression">Log expression<input value={rule.log_expression} maxLength={4096} placeholder="Optional, e.g. ${last.orderId}" onChange={event => patchRule(key, { log_expression: event.target.value })}/></label>}
            <small>{count} {count === 1 ? 'match' : 'matches'} this session</small>
            <button type="button" onClick={() => setRuleDraft(current => current.filter(item => breakpointKey(item) !== key))}>Remove rule</button>
          </fieldset>;
        }) : <p>Add a breakpoint from an activity’s context menu. Use Log only to record a match without pausing.</p>}
      </section>
      {!offline && <><section className="debug-tool-section"><h3>WATCH EXPRESSIONS</h3><textarea value={watchText} onChange={(event) => setWatchText(event.target.value)} placeholder={'One expression per line\n${last.orderId}\n${vars.retryCount}'}/><div className="debug-watch-results">{(state.watchValues || []).map((item: any) => <article key={item.expression}><code>{item.expression}</code><pre>{item.error || formatted(item.value)}</pre></article>)}</div></section>
      <section className="debug-tool-section"><h3>LIVE VARIABLES</h3>
        <div className="debug-task-variables">
          <h4 className="resource-icon-label"><TaskVariableIcon aria-hidden="true"/>Task Variables</h4>
          {state.currentTaskId && ["paused", "running"].includes(state.status) &&
            <p>{tasks.find((item: Task) => item.id === state.currentTaskId)?.name || state.currentTaskId}
              {state.activeThreadId ? ` · Thread ${state.activeThreadId}` : ""}</p>}
          {state.taskVariables?.length ? state.taskVariables.map((variable: any) =>
            <div key={variable.name} className="debug-task-variable">
              <DebugPayloadEditor title={`${variable.name} · ${variable.dataType}`} value={variable.value} icon={<TaskVariableIcon aria-hidden="true"/>}/>
              <button type="button" disabled={state.status !== "paused"} aria-label={`Edit ${variable.name}`}
                onClick={() => {
                  setEditPath(`vars.${variable.name}`);
                  setEditValue(JSON.stringify(variable.value ?? null));
                  dialogRef.current?.querySelector<HTMLInputElement>('input[aria-label="Debug value"]')?.focus();
                }}>Edit</button>
            </div>)
            : <p>No declared Task Variables in the active scope.</p>}
        </div>
        <div className="debug-task-variables">
          <h4 className="resource-icon-label"><SharedVariableIcon/>Shared Variables</h4>
          <div className="debug-variable-grid">
            <article><h5 className="resource-icon-label"><SharedVariableIcon scope="application"/>Application Shared Variables</h5><pre>{formatted(state.sharedVariables?.application ?? {})}</pre></article>
            <article><h5 className="resource-icon-label"><SharedVariableIcon scope="job"/>Job Shared Variables</h5><pre>{formatted(state.sharedVariables?.job ?? {})}</pre></article>
          </div>
        </div>
        <div className="debug-variable-grid"><DebugPayloadEditor title="INPUT" value={state.variables?.input}/><DebugPayloadEditor title="LAST OUTPUT" value={state.variables?.last}/><DebugPayloadEditor title="VARIABLES" value={state.variables?.vars}/>{state.variables?.context?.properties && <DebugPayloadEditor title="PROPERTIES FROM THE CALLER" value={state.variables.context.properties}/>}<DebugPayloadEditor title="PROCESS CONTEXT" value={state.variables?.context}/></div>
      </section>
      <section className="debug-tool-section debug-evaluate"><h3>EVALUATE</h3><div><input value={expression} onChange={(event) => setExpression(event.target.value)} placeholder="${last.customer.id}"/><button onClick={() => act("evaluate", { expression })}>Evaluate</button></div>{state.lastEvaluation && <pre>{state.lastEvaluation.error || formatted(state.lastEvaluation.value)}</pre>}</section>
      <section className="debug-tool-section debug-edit"><h3>EDIT PAUSED VALUE</h3><p>Replace input, last or a variable with an object, array, text, or null. A declared Task Variable keeps its declared type and schema.</p><div><input aria-label="Debug value path" value={editPath} onChange={(event) => setEditPath(event.target.value)} placeholder="input, last, input.field or vars.name"/><input aria-label="Debug value" value={editValue} onChange={(event) => setEditValue(event.target.value)} placeholder='JSON or text value'/><button disabled={state.status !== "paused" || toolBusy} onClick={setRuntimeValue}>Set value</button></div></section>
      <section className="debug-tool-section debug-activity-test"><h3>ACTIVITY TEST BENCH</h3><p>Pause first. Preview resolves mappings without executing. Run once uses isolated test data and leaves the paused flow in place. Real connector, file, and script actions can change external systems. Work already started can continue after the timeout.</p>
        <div className="debug-test-workspace">
        <DebugActivityTree tasks={tasks} taskId={testTask} activityId={testActivity} busy={toolBusy} onSelect={selectTestTarget}/>
        <div className="debug-test-inputs">
        <h3>{selectedProcess?.name || "Select a process"}{testActivity && selectedTestActivity ? ` / ${selectedTestActivity.name}` : " / Process input"}</h3>
        <DebugInputCases key={JSON.stringify([state.sessionId, testTask])} sessionId={state.sessionId} taskId={testTask}
          currentTaskId={state.currentTaskId} currentActivityId={state.currentActivityId} paused={state.status === "paused"}
          liveListener={!!state.listenerMode} busy={toolBusy} onDownload={onDownload}
          onLoad={input => {setPayloadFormat("json"); setTestInput(formatted(input)); setToolError(""); setToolMessage("Case loaded into the Test Bench.");}}
          onApply={(action, task_id, activity_id, value) => {void runTool(action, {task_id, activity_id, value});}}/>
        {!testActivity && <p>{entryActivity ? `Process input is supplied to entry activity “${entryActivity.name}”. Run once tests that activity only; it does not run the entire process.` : "This process has no unique entry activity. Select an activity from the tree."}</p>}
        <label>Payload format<select value={payloadFormat} onChange={event => setPayloadFormat(event.target.value)}><option value="json">JSON (object, array, or scalar)</option><option value="text">Raw text / XML</option></select></label>
        <label>Test payload / mock output<textarea value={testInput} onChange={event => setTestInput(event.target.value)} spellCheck={false}/></label>
        <label>Input field overrides (JSON object; applied after mappings)<textarea value={testFields} onChange={event => setTestFields(event.target.value)} placeholder={'{"message":"test", "destination":"test.queue"}'} spellCheck={false}/></label>
        <label>Output assertion (optional)<input value={assertion} onChange={event => setAssertion(event.target.value)} placeholder="${last.count} > 0"/></label>
        <label>Run-once timeout (seconds)<input type="number" min="0.1" max="60" step="0.1" value={testTimeout} onChange={event => setTestTimeout(event.target.value)}/></label>
        <div className="debug-test-actions"><button disabled={state.status !== "paused" || toolBusy || !selectedTestActivity} onClick={() => test("preview_activity")}>Preview inputs</button><button disabled={state.status !== "paused" || toolBusy || !selectedTestActivity} onClick={() => test("test_activity")}>Run once (real)</button><button disabled={state.status !== "paused" || state.pausePhase === "after" || toolBusy || testTask !== state.currentTaskId || selectedTestActivity?.id !== state.currentActivityId} onClick={() => test("mock_step")}>Use mock output & step</button><button disabled={toolBusy} onClick={() => { selectTestTarget(state.currentTaskId, state.currentActivityId || ""); setPayloadFormat("json"); setTestInput(formatted(state.variables?.last)); }}>Load paused activity</button></div>
        {state.lastActivityTest && <><h3>LAST TEST RESULT</h3><pre>{formatted(state.lastActivityTest)}</pre></>}
        {!!state.testHistory?.length && <details><summary>Recent test results ({state.testHistory.length})</summary><pre>{formatted(state.testHistory)}</pre></details>}
        </div></div>
      </section></>}
      {toolError && <p role="alert" className="editor-error">{toolError}</p>}{toolMessage && <p role="status">{toolMessage}</p>}
      {state.lastException && <section className="debug-tool-section debug-exception"><h3>LAST EXCEPTION</h3><pre>{formatted(state.lastException)}</pre></section>}
    </main><footer>{!offline && <span>Pause reason: <b>{state.pauseReason || "none"}</b></span>}<button onClick={onClose}>Close</button><button className="primary" disabled={toolBusy} onClick={apply}>Apply debugger settings</button></footer>
  </div></ModalLayer>;
}
