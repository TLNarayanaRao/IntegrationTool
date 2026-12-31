import { studioEnvironmentEnabled } from "./studioObjectName";
import { readTextFile } from "./textFile";
import { useEffect, useId, useMemo, useRef, useState, type SetStateAction } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { PropertiesIcon } from "./VariableIcons";
import SubtaskInputEditor from "./SubtaskInputEditor";
import { decodeSubtaskXmlFile, guidedInputFields, newSubtaskInputDraft, parseInputJson, readSubtaskInput, selectedSubtaskFile, subtaskInputFormat, type FileInputMethod, type SubtaskInputDraft } from "./subtaskInput";
import { executionReadiness, launchEntry, launchTaskChoices, maxLaunchTasks, mockSuiteChoices, parseLaunchInput, selectedLaunchMode, type LaunchProject, type LaunchTask, type SetupMode, type SubtaskInputFormat, type SubtaskInputReport, type TaskLaunch } from "./executionSetup";
import type { ValidationIssue } from "./ValidationReview";
import { rememberLaunchInputs, type SavedLaunchInputs } from "./launchInputs";
import "./execution-setup.css";

type TaskInput = {payload?: string; properties?: string; report?: SubtaskInputReport; draft?: SubtaskInputDraft};
const emptyDraft = newSubtaskInputDraft();
// A remembered form is no use once the task has no fields to fill in.
const reusableDraft = (draft: SubtaskInputDraft | undefined, report: SubtaskInputReport) =>
  draft && (draft.method !== "form" || guidedInputFields(report).length) ? draft : newSubtaskInputDraft(report);

function readProperties(text: string | undefined) {
  if (!text?.trim()) return undefined;
  let value: Record<string, unknown>;
  try { value = parseLaunchInput(text, parseInputJson); }
  catch { throw new Error('Properties must be a JSON object, for example {"orderId": "42"}.'); }
  return Object.keys(value).length ? value : undefined;
}

export default function ExecutionSetupDialog({ project, initialTask, initialMode, activeEnvironment, busy, validate, checkSubtaskInput, onFinding, onConnection, onProperties, savedInputs = {}, onRemember, onStart, onClose }: {
  project: LaunchProject;
  initialTask: string;
  initialMode: SetupMode;
  activeEnvironment: string;
  busy: boolean;
  validate: (taskIds: string[], environment: string) => ValidationIssue[];
  checkSubtaskInput: (taskId: string, input?: unknown, format?: SubtaskInputFormat, signal?: AbortSignal) => Promise<SubtaskInputReport>;
  onFinding: (issue: ValidationIssue) => void;
  onConnection: (id: string, environment: string) => void;
  onProperties: (environment: string) => void;
  savedInputs?: SavedLaunchInputs;
  onRemember?: (inputs: SavedLaunchInputs) => void;
  onStart: (launches: TaskLaunch[]) => void;
  onClose: () => void;
}) {
  const title = useId();
  const [setupMode, setSetupMode] = useState(initialMode);
  const [selectedIds, setSelectedIds] = useState<string[]>(initialTask ? [initialTask] : []);
  const [taskId, setTaskId] = useState(initialTask);
  const [environment, setEnvironment] = useState(activeEnvironment);
  const [inputs, setInputs] = useState<Record<string, TaskInput>>(savedInputs);
  const [capture, setCapture] = useState(true);
  const [retainHistoryInput, setRetainHistoryInput] = useState(false);
  const mockSuites = useMemo(() => mockSuiteChoices(project.test_suites), [project.test_suites]);
  const [mockSuite, setMockSuite] = useState("");
  const [mockCase, setMockCase] = useState("");
  const [mockOnly, setMockOnly] = useState(false);
  const chosenSuite = mockSuites.find(item => item.name === mockSuite);
  const [error, setError] = useState("");
  const [inputCheck, setInputCheck] = useState<string[]>();
  const [checking, setChecking] = useState(false);
  const [contractError, setContractError] = useState("");
  const inputFileRevision = useRef(new Map<string, number>());
  const validation = useRef<AbortController | null>(null);
  useEffect(() => () => validation.current?.abort(), []);
  const checkInput = useRef(checkSubtaskInput);
  checkInput.current = checkSubtaskInput;
  const [view, setView] = useState<"launch" | "readiness">("launch");
  const environments = Object.keys(project.properties).filter(studioEnvironmentEnabled);
  const profile = environments.includes(environment) ? environment : environments[0] || "";
  const choices = useMemo(() => launchTaskChoices(project.tasks, setupMode), [project.tasks, setupMode]);
  const selectedTasks = useMemo(() => choices.filter(item => selectedIds.includes(item.id)), [choices, selectedIds]);
  const task = selectedTasks.find(item => item.id === taskId) || selectedTasks[0];
  const mode = selectedLaunchMode(setupMode, task);
  const debugWithInput = setupMode === "debug-input";
  const selectedId = task?.id;
  const entry = task && launchEntry(task);
  const canSupplyInput = (candidate: LaunchTask) => selectedLaunchMode(setupMode, candidate) === "subtask" || debugWithInput || launchEntry(candidate).kind === "once";
  const acceptsInput = !!task && canSupplyInput(task);
  const input = selectedId ? inputs[selectedId] : undefined;
  const inputReport = input?.report;
  const subtaskDraft = input?.draft || emptyDraft;
  const payload = input?.payload ?? "{}";
  const toggleTask = (id: string, checked: boolean) => {
    setSelectedIds(current => checked ? [...current, id] : current.filter(value => value !== id));
    if (checked) setTaskId(id);
    setError(""); setInputCheck(undefined);
  };
  const changeMode = (next: SetupMode) => {
    const eligible = new Set(launchTaskChoices(project.tasks, next).map(item => item.id));
    setSelectedIds(current => current.filter(id => eligible.has(id)));
    setSetupMode(next);
    setError(""); setInputCheck(undefined);
  };
  const readiness = useMemo(() => view === "readiness" && selectedTasks.length && profile ? executionReadiness(project, selectedTasks, profile) : null, [project, selectedTasks, profile, view]);
  const findings = useMemo(() => readiness ? validate(readiness.taskIds, profile) : [], [profile, readiness, validate]);
  const inputFields = useMemo(() => inputReport ? guidedInputFields(inputReport) : [], [inputReport]);
  useEffect(() => {
    setInputCheck(undefined);
    setContractError("");
    if (mode !== "subtask" || !selectedId || inputReport) return;
    const controller = new AbortController();
    checkInput.current(selectedId, undefined, undefined, controller.signal).then(report => {
      if (!controller.signal.aborted) {
        setInputs(current => ({...current, [selectedId]: {...current[selectedId], report, draft:reusableDraft(current[selectedId]?.draft, report)}}));
      }
    }).catch(problem => {
      if (!controller.signal.aborted) setContractError(problem instanceof Error ? problem.message : String(problem));
    });
    return () => controller.abort();
  }, [mode, selectedId, inputReport]);
  const updateDraftFor = (id: string, update: SetStateAction<SubtaskInputDraft>) => {
    setInputs(current => {
      const previous = current[id];
      const draft = typeof update === "function" ? update(previous?.draft || emptyDraft) : update;
      return {...current, [id]: {...previous, draft}};
    });
  };
  const updateSubtaskDraft = (update: SetStateAction<SubtaskInputDraft>) => {
    if (selectedId) updateDraftFor(selectedId, update);
    setError("");
    setInputCheck(undefined);
  };
  const loadSubtaskFile = async (file: File, method: FileInputMethod) => {
    if (!selectedId) return;
    const key = JSON.stringify([selectedId, method]);
    const revision = (inputFileRevision.current.get(key) || 0) + 1;
    inputFileRevision.current.set(key, revision);
    updateSubtaskDraft(current => ({...current, [method]:{name:file.name}}));
    try {
      const text = (method === "xml-file" ? decodeSubtaskXmlFile(await file.arrayBuffer()) : await readTextFile(file)).replace(/^\uFEFF/, "");
      if (revision === inputFileRevision.current.get(key)) updateDraftFor(selectedId, current => ({...current, [method]:{name:file.name, text}}));
    } catch {
      if (revision === inputFileRevision.current.get(key)) updateDraftFor(selectedId, current => ({
        ...current, [method]:{name:file.name, error:method === "xml-file" ? "Could not read this XML file. Check its encoding or save it as UTF-8." : "The selected file could not be read."},
      }));
    }
  };
  const changePayload = (text: string) => {
    if (selectedId) setInputs(current => ({...current, [selectedId]: {...current[selectedId], payload:text}}));
    setError(""); setInputCheck(undefined);
  };
  const parseInput = (text: string) => {
    try { return mode === "subtask" ? parseInputJson(text) : parseLaunchInput(text, parseInputJson); }
    catch (problem) {
      setError(problem instanceof SyntaxError ? "Enter valid JSON before launching." : (problem as Error).message);
      return undefined;
    }
  };
  const selectedFile = selectedSubtaskFile(subtaskDraft);
  const readingFile = !!selectedFile && selectedFile.text === undefined && !selectedFile.error;
  const invalidStarter = selectedTasks.find(item => selectedLaunchMode(setupMode, item) === "run" && launchEntry(item).kind === "invalid");
  const blocked = busy || checking || !task || !profile || !!invalidStarter || readingFile || (mode === "subtask" && !inputReport);
  const start = async (validateOnly = false) => {
    if (blocked || !task || validation.current) return;
    const controller = new AbortController();
    validation.current = controller;
    setError("");
    setChecking(true);
    const launches: TaskLaunch[] = [];
    for (const candidate of validateOnly ? [task] : selectedTasks) {
      try {
        const candidateMode = selectedLaunchMode(setupMode, candidate);
        const saved = inputs[candidate.id];
        const draft = saved?.draft || emptyDraft;
        const text = saved?.payload || "{}";
        const supplied = canSupplyInput(candidate);
        let report = saved?.report;
        // Only the task shown in the dialog has read its Start fields. Without them, remembered values would be left out.
        if (candidateMode === "subtask" && !report && draft.method === "form" && Object.keys(draft.values).length) {
          report = await checkSubtaskInput(candidate.id, undefined, undefined, controller.signal);
          if (controller.signal.aborted) return;
        }
        const input = candidateMode === "subtask"
          ? readSubtaskInput(draft, report ? guidedInputFields(report) : [])
          : supplied ? parseLaunchInput(text.trim() || "{}", parseInputJson) : {};
        const inputFormat = candidateMode === "subtask" ? subtaskInputFormat(draft.method) : undefined;
        if (candidateMode === "subtask") {
          const result = await checkSubtaskInput(candidate.id, input, inputFormat, controller.signal);
          if (controller.signal.aborted) return;
          if (validateOnly) setInputCheck(result.errors);
          if (result.errors.length && !validateOnly) throw new Error(result.errors.join(" · "));
        }
        const sent = candidate.kind === "subtask" ? readProperties(saved?.properties) : undefined;
        launches.push({mode:candidateMode, taskId:candidate.id, options:{input, environment:profile, capture,
          testSubtask:candidateMode === "subtask", inputFormat, retainHistoryInput:supplied && retainHistoryInput, ...(sent ? {taskProperties:sent} : {}),
          ...(candidateMode === "debug" ? {debugTestMode:debugWithInput, pauseAtEntry:debugWithInput,
            ...(chosenSuite ? {mockSuite: chosenSuite.name, mockCase: mockCase ? Number(mockCase) : undefined, mockOnly} : {})} : {}),
        }});
      } catch (problem) {
        if (controller.signal.aborted) return;
        setTaskId(candidate.id);
        setError(`${candidate.name}: ${problem instanceof SyntaxError ? "Enter valid JSON before launching." : problem instanceof Error ? problem.message : String(problem)}`);
        setView("launch");
        setChecking(false);
        validation.current = null;
        return;
      }
    }
    setChecking(false);
    validation.current = null;
    if (validateOnly) return;
    onRemember?.(rememberLaunchInputs(savedInputs, inputs, launches));
    onStart(launches);
  };

  return <ModalLayer><form className="execution-setup" role="dialog" aria-modal="true" aria-labelledby={title}
    onSubmit={event => { event.preventDefault(); void start(); }}
    onKeyDown={event => {
      event.stopPropagation();
      if (event.key === "Escape") { event.preventDefault(); onClose(); }
      if (event.key === "Tab") {
        const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("button:enabled, input:enabled, select:enabled, textarea:enabled, summary"))
          .filter(control => control.getClientRects().length > 0);
        const last = controls[controls.length - 1];
        const edge = event.shiftKey ? controls[0] : last;
        if (document.activeElement === edge) {
          event.preventDefault();
          (event.shiftKey ? last : controls[0])?.focus();
        }
      }
    }}>
    <header><h2 id={title}>Execution Setup</h2><button type="button" aria-label="Close execution setup" onClick={onClose}><X aria-hidden="true"/></button></header>
    <div className="execution-setup-body">
      <div className="execution-setup-controls">
        <label>Mode<select autoFocus disabled={checking} value={setupMode} onChange={event => changeMode(event.target.value as SetupMode)}>
          <option value="run">Run</option><option value="subtask">Test Subtask</option><option value="debug">Debug</option><option value="debug-input">Debug with Input</option>
        </select></label>
        <label>Environment<select disabled={checking} value={profile} onChange={event => setEnvironment(event.target.value)}>
          {!environments.length && <option value="">No environment profiles</option>}
          {environments.map(name => <option key={name}>{name}</option>)}
        </select></label>
      </div>
      <nav aria-label="Execution setup views">
        <button type="button" aria-pressed={view === "launch"} onClick={() => setView("launch")}>Launch</button>
        <button type="button" aria-pressed={view === "readiness"} onClick={() => setView("readiness")}>Readiness</button>
      </nav>
      <div className="execution-setup-content">
        <fieldset className="execution-task-list" disabled={checking}>
          <legend>Tasks · {selectedTasks.length} of {choices.length} selected</legend>
          <div className="execution-task-options">
            {choices.map(item => <label key={item.id}>
              <input type="checkbox" aria-label={`${item.package_path ? `${item.package_path} / ` : ""}${item.name}`}
                checked={selectedIds.includes(item.id)}
                disabled={!selectedIds.includes(item.id) && selectedTasks.length >= maxLaunchTasks}
                onChange={event => toggleTask(item.id, event.target.checked)}/>
              <span>{item.package_path ? `${item.package_path} / ` : ""}{item.name}</span><small>{item.kind === "starter" ? "Starter" : "Subtask"}</small>
            </label>)}
            {!choices.length && <p>No eligible tasks.</p>}
          </div>
        </fieldset>
        {selectedTasks.length >= maxLaunchTasks && <p>Choose up to {maxLaunchTasks} tasks per launch.</p>}
        {invalidStarter && <p role="alert">{invalidStarter.name} needs exactly one starter entry activity. Review its flow before running.</p>}
        {selectedTasks.length > 1 && <label className="execution-task-configure">Configure task<select value={selectedId} disabled={checking}
          onChange={event => {setTaskId(event.target.value); setError("");}}>
          {selectedTasks.map(item => <option key={item.id} value={item.id}>{item.package_path ? `${item.package_path} / ` : ""}{item.name}</option>)}
        </select></label>}
        {view === "launch" && <>
          {!task && <p>Select a task to configure this execution.</p>}
          {debugWithInput && task && <p>Debug starts paused at the selected task entry without starting a live listener.</p>}
          {setupMode === "debug" && task && <p>{entry?.kind === "listener" || entry?.kind === "schedule" ? "Debug starts the selected live entry and waits for an event." : "Debug uses the configured breakpoints and pause settings."}</p>}
          {mode === "run" && entry?.kind === "listener" && <p><strong>{entry.name}</strong> will start a live receiver. The sender supplies input when an event arrives.</p>}
          {mode === "run" && entry?.kind === "schedule" && <p><strong>{entry.name}</strong> will start the configured schedule. The timer supplies each event.</p>}
          {mode === "subtask" && task && <>
            <p>Runs this Subtask from its Start activity using the selected environment. Its activities execute normally.</p>
            {!inputReport && !contractError && <p role="status">Loading Start input structure…</p>}
            {contractError && <p role="alert">{contractError}</p>}
            {inputReport?.format === "none" && <p>Start has no input schema. Choose No input to run with an empty object.</p>}
            {inputReport && inputReport.format !== "none" && <details>
              <summary>{inputReport.name} · {inputReport.format === "xsd" ? "XSD structure" : "JSON Schema"}</summary>
              {inputReport.format === "xsd" && <p>Paste or load XML, or use JSON with the selected XML root as its top-level field.</p>}
              {!!inputReport.fields?.length && <ul>{inputReport.fields.map(field => <li key={field.path}>
                <code>{field.path}</code><span>{field.type}{field.repeating ? " · repeating" : ""}{field.required ? " · required" : ""}</span>
              </li>)}</ul>}
            </details>}
            {inputReport && <SubtaskInputEditor key={selectedId} report={inputReport} fields={inputFields}
              draft={subtaskDraft} update={updateSubtaskDraft} loadFile={(file, method) => void loadSubtaskFile(file, method)} disabled={checking}
              onError={setError} validate={() => void start(true)} validationDisabled={blocked}/>}
          </>}
          {acceptsInput && mode !== "subtask" && <>
            <label>Initial task input (JSON)<textarea disabled={checking} value={payload} onChange={event => changePayload(event.target.value)} spellCheck={false}/></label>
            <div className="execution-setup-actions">
              <label>Load JSON file<input disabled={checking} type="file" accept=".json,application/json" onChange={async event => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (!file) return;
                try { changePayload((await readTextFile(file)).replace(/^\uFEFF/, "")); }
                catch { setError("The selected file could not be read."); }
              }}/></label>
              <button type="button" disabled={checking} onClick={() => {
                const value = parseInput(payload);
                if (value !== undefined) changePayload(JSON.stringify(value, null, 2));
              }}>Format JSON</button>
              <button type="button" disabled={checking} onClick={() => changePayload("{}")}>Reset input</button>
            </div>
          </>}
          {task?.kind === "subtask" && <label>Properties from the caller (JSON, optional)<textarea disabled={checking} rows={2} spellCheck={false}
            value={input?.properties || ""} placeholder={'{"orderId": "42"}'}
            onChange={event => { const text = event.target.value; setInputs(current => ({...current, [task.id]: {...current[task.id], properties:text}})); setError(""); }}/>
            <small>The Sub Task reads them as {"${context.properties.orderId}"}.</small></label>}
          {mode === "debug" && <label className="execution-setup-capture"><input type="checkbox" checked={capture} onChange={event => setCapture(event.target.checked)}/> Record thread paths</label>}
          {mode === "debug" && <fieldset className="execution-setup-mocks" disabled={checking}>
            <legend>Debug with mocks</legend>
            {mockSuites.length ? <>
              <div className="execution-setup-actions">
                <label>MYPYUnit suite<select value={mockSuite} onChange={event => { setMockSuite(event.target.value); setMockCase(""); }}>
                  <option value="">Off · call activities normally</option>
                  {mockSuites.map(item => <option key={item.name} value={item.name}>{item.name} · {item.mocks} mock{item.mocks === 1 ? "" : "s"}</option>)}
                </select></label>
                {chosenSuite && <label>Case<select value={mockCase} onChange={event => setMockCase(event.target.value)}>
                  <option value="">All cases (first mock per activity)</option>
                  {chosenSuite.cases.filter(item => item.mocks).map(item => <option key={item.number} value={item.number}>{item.number}. {item.name}</option>)}
                </select></label>}
              </div>
              {chosenSuite && <label><input type="checkbox" checked={mockOnly} onChange={event => setMockOnly(event.target.checked)}/> Block unmocked connector activities (fail instead of calling live systems)</label>}
              <small>Mocked activities return the suite's output or fault instead of executing. Other activities run normally unless blocked.</small>
            </> : <small>Add mocks to a MYPYUnit suite to debug without calling live connectors.</small>}
          </fieldset>}
          {error && <p role="alert">{error}</p>}
          {inputCheck && (inputCheck.length ? <ul role="alert">{inputCheck.map((message, index) => <li key={index}>{message}</li>)}</ul>
            : <p role="status">Input is valid.</p>)}
        </>}
        {view === "readiness" && readiness && <>
          <p>Configuration check for <strong>{profile}</strong>. Live connectivity is tested from each connection editor.</p>
          <h3>Shared connections</h3>
          {readiness.connections.length ? <ul>{readiness.connections.map(connection => <li key={connection.id}>
            <span><strong>{connection.name}</strong> · {connection.missing ? "Missing" : connection.type}<small>{connection.usedBy.join(", ")}</small></span>
            {!connection.missing && <button type="button" onClick={() => onConnection(connection.id, profile)}>Open connection</button>}
          </li>)}</ul> : <p>No statically referenced shared connections.</p>}
          <h3>Environment properties</h3>
          <p>{readiness.propertyCount} referenced {readiness.propertyCount === 1 ? "property" : "properties"}{!readiness.propertyFindings.length ? " · no missing or empty values" : ""}.</p>
          {readiness.propertyFindings.length > 0 && <ul>{readiness.propertyFindings.map(({key, status}) => <li key={key}><code>{key}</code><strong>{status}</strong></li>)}</ul>}
          <button type="button" className="resource-icon-label" onClick={() => onProperties(profile)}><PropertiesIcon aria-hidden="true"/>Open {profile}.properties</button>
          <h3>Flow and mapping findings</h3>
          <p>{readiness.taskIds.length} {readiness.taskIds.length === 1 ? "task" : "tasks"} checked · {findings.length} {findings.length === 1 ? "finding" : "findings"}</p>
          {findings.length > 0 && <ul>{findings.map(issue => <li key={issue.id}><span><strong>{issue.severity} · {issue.category}</strong><small>{issue.message}</small></span>
            <button type="button" onClick={() => onFinding(issue)}>Open finding</button>
          </li>)}</ul>}
          {readiness.runtimeDependencies && <p>Some task or connection dependencies resolve at runtime. The list covers references Studio can resolve for this environment.</p>}
        </>}
        {view === "readiness" && !readiness && <p>Select a task and an environment to review dependencies.</p>}
      </div>
    </div>
    <footer>
      {selectedTasks.some(canSupplyInput) && <label><input type="checkbox" checked={retainHistoryInput} onChange={event => setRetainHistoryInput(event.target.checked)}/> Save input in execution history</label>}
      <button type="button" onClick={onClose}>Cancel</button>
      <button type="submit" className="primary" disabled={blocked}>
        {checking ? "Validating…" : selectedTasks.length > 1
          ? `${mode === "debug" ? "Debug" : "Run"} ${selectedTasks.length} tasks`
          : mode === "subtask" ? "Run Subtask test" : mode === "debug" ? debugWithInput ? "Start paused" : "Start Debugging" : entry?.kind === "listener" ? "Start listener" : entry?.kind === "schedule" ? "Start schedule" : "Run task"}
      </button>
    </footer>
  </form></ModalLayer>;
}
