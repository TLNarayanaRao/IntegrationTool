import { errorText } from "./apiError";
import { readTextFile } from "./textFile";
// Activity-specific editor panels (Call Task routing, Build Catch, Scheduler,
// transform script, mapping policies). Kept out of ActivityEditor.tsx so the
// activity-editor chunk stays under the per-chunk size budget as activities grow.
import { useEffect, useState } from "react";
import { AlertTriangle, CalendarClock, CheckCircle2, FlaskConical, ShieldAlert, Sparkles, WandSparkles, Workflow } from "lucide-react";
import DataNodeIcon from "./DataNodeIcon";
import PropertyField from "./PropertyField";
import TransformerFeatures, { TransformStreamEditor } from "./TransformerFeatures";
import XsdStructurePicker from "./XsdStructurePicker";
import { selectedSchemaText } from "./xsdSelection";
import { resolveWorkspaceSubtask } from "./studioObjectName";

const Braces = DataNodeIcon;

export function CallTaskRoutingEditor({ config, tasks, set }: any) {
  const subtasks = (tasks || []).filter((task: any) => task.kind === "subtask");
  const expression = String(config.dynamicTaskId || ""), literal = expression && !expression.startsWith("${");
  const resolvedDesignTime = resolveWorkspaceSubtask(subtasks, literal ? expression : config.taskId || "");
  return <section className="call-task-routing">
    <header><Workflow/><span><b>DYNAMIC SUB TASK ROUTING</b></span><i>{expression ? "EXPRESSION DECIDES" : "SELECTED SUB TASK"}</i></header>
    <div><label>Dynamic ID/name expression<PropertyField label="Dynamic ID/name expression" name="dynamicTaskId" value={expression} onChange={value => set("dynamicTaskId", value)} placeholder="${properties.routing.targetTask}"/></label></div>
    <footer><span><b>Design-time interface</b>{resolvedDesignTime ? `${resolvedDesignTime.name} (${resolvedDesignTime.id})` : "No valid Sub Task selected"}</span><span><b>Runtime precedence</b>expression, or the selected Sub Task when it is empty · unknown name: TASK_NOT_FOUND</span></footer>
  </section>;
}

export function CatchAIEditor({ nodeId, exceptionTypes, handleExceptions }: any) {
  const [selected, setSelected] = useState<string[]>([]);
  const exceptionKey = exceptionTypes.join("|");
  useEffect(() => setSelected([]), [nodeId, exceptionKey]);
  const toggle = (type: string) => setSelected((current) => current.includes(type) ? current.filter((item) => item !== type) : [...current, type]);
  return <section className="catch-ai-editor">
    <header><ShieldAlert/><span><b>Build Catch · Task exception analyzer</b></span><i>{exceptionTypes.length} FOUND</i></header>
    <div className="catch-ai-actions"><button type="button" onClick={() => setSelected(exceptionTypes)}>Select all</button><button type="button" onClick={() => setSelected([])}>Clear</button></div>
    <div className="catch-ai-types">{exceptionTypes.map((type: string) => <label key={type} className={selected.includes(type) ? "selected" : ""}><input type="checkbox" checked={selected.includes(type)} onChange={() => toggle(type)}/><ShieldAlert/><span><b>{type}</b></span></label>)}</div>
    <footer><span>Generated Throw activities map the caught error type, code, message, details, and stack trace automatically.</span><button type="button" disabled={!selected.length} onClick={() => handleExceptions?.(selected)}><ShieldAlert/> Handle {selected.length || "selected"} exception{selected.length === 1 ? "" : "s"}</button></footer>
  </section>;
}

export function SchedulerEditor({ config, set }: any) {
  const mode = config.scheduleMode || "dateTime";
  return <section className="scheduler-editor">
    <header><CalendarClock/><span><b>Scheduler trigger</b></span></header>
    <div className="scheduler-mode-tabs" role="tablist">
      <button type="button" className={mode === "dateTime" ? "active" : ""} onClick={() => set("scheduleMode", "dateTime")}>Date &amp; time</button>
      <button type="button" className={mode === "cron" ? "active" : ""} onClick={() => set("scheduleMode", "cron")}>Cron</button>
    </div>
    {mode === "dateTime" ? <div className="scheduler-fields">
      <label>First execution date and time<PropertyField label="First execution date and time" name="scheduledDateTime" type="datetime-local" value={config.scheduledDateTime} onChange={value => set("scheduledDateTime", value)}/></label>
      <label>Time zone<select value={config.timezone || "local"} onChange={(event) => set("timezone", event.target.value)}><option value="local">Machine local time</option><option value="UTC">UTC</option></select></label>
      <label className="scheduler-check"><input type="checkbox" checked={!!config.repeatEnabled} onChange={(event) => set("repeatEnabled", event.target.checked)}/> Repeat after the first execution</label>
      {config.repeatEnabled && <><label>Every<PropertyField label="Every" name="interval" type="number" min={1} value={config.interval || 1} onChange={value => set("interval", value)}/></label><label>Interval unit<select value={config.unit || "minutes"} onChange={(event) => set("unit", event.target.value)}><option>seconds</option><option>minutes</option><option>hours</option><option>days</option></select></label></>}
    </div> : <div className="scheduler-fields cron-fields">
      <label>Cron expression<PropertyField label="Cron expression" name="cronExpression" value={config.cronExpression || "0 * * * *"} onChange={value => set("cronExpression", value)} placeholder="minute hour day month weekday"/></label>
      <label>Time zone<select value={config.timezone || "local"} onChange={(event) => set("timezone", event.target.value)}><option value="local">Machine local time</option><option value="UTC">UTC</option></select></label>
    </div>}
    <label className="scheduler-run-once"><input type="checkbox" checked={config.runOnceOnLocalStart !== false} onChange={(event) => set("runOnceOnLocalStart", event.target.checked)}/><span><b>Run once now for local Run/Debug</b></span></label>
  </section>;
}

export function ScriptTransformScriptEditor({ config, schemas, setConfig }: any) {
  const [status, setStatus] = useState("");
  const templates = [
    { name: "Map collection", script: `%mina 2.0\noutput application/json\nfun normalize(value) = upper(trim(value))\n---\npayload.items map (item) -> {\n  id: item.id as String,\n  name: normalize(item.name default "")\n}` },
    { name: "Group records", script: `%mina 2.0\noutput application/json\n---\npayload.items groupBy (item) -> item.category default "unclassified"` },
    { name: "Enrich message", script: `%mina 2.0\noutput application/json\n---\n{\n  data: payload,\n  requestId: attributes.requestId default "",\n  region: vars.region default "global"\n}` },
    { name: "CSV to JSON", script: `%mina 2.0\ninput payload text/csv\noutput application/json\n---\npayload` },
    { name: "Filter object", script: `%mina 2.0\noutput application/json\n---\npayload filterObject (value, key, index) -> value != null` },
    { name: "Highest score", script: `%mina 2.0\noutput application/json\n---\npayload.items maxBy (item) -> item.score` },
  ];
  const chooseSchema = (key: "sourceSchemaId" | "targetSchemaId", id: string) => {
    const schema = schemas.find((item: any) => item.id === id);
    setConfig({ [key]: id, [key === "sourceSchemaId" ? "sourceSchema" : "targetSchema"]: schema?.content || {}, [key === "sourceSchemaId" ? "sourceSchemaText" : "targetSchemaText"]: "" });
  };
  const generate = async () => {
    setStatus("Generating a reviewable transform draft…");
    try {
      const response = await fetch("/api/transform-script/generate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ sourceSchema: config.sourceSchema || {}, targetSchema: config.targetSchema || {}, threshold: config.threshold || 70 }) });
      const result = await response.json();
      if (!response.ok) throw new Error(errorText(result, "AI transform generation failed"));
      setConfig({ script: result.script, aiRecommendations: result.recommendations, aiReviewRequired: true });
      setStatus(`${result.recommendations?.length || 0} schema recommendations generated. Review and test the script before saving the project.`);
    } catch (error: any) { setStatus(error.message || "AI generation failed"); }
  };
  return <section className="script_transform-editor">
    <header><Braces/><span><b>TRANSFORM SCRIPT</b></span><button type="button" onClick={generate}><Sparkles/> AI generate</button></header>
    <div className="script_transform-contracts">
      <label>Source schema<select value={config.sourceSchemaId || ""} onChange={(event) => chooseSchema("sourceSchemaId", event.target.value)}><option value="">Runtime payload / no schema</option>{schemas.map((schema: any) => <option key={schema.id} value={schema.id}>{schema.name}</option>)}</select></label>
      <label>Single-output target schema<select disabled={!!config.outputs?.length} value={config.targetSchemaId || ""} onChange={(event) => chooseSchema("targetSchemaId", event.target.value)}><option value="">Dynamic output / no schema</option>{schemas.map((schema: any) => <option key={schema.id} value={schema.id}>{schema.name}</option>)}</select></label>
      <label>Input MIME type<select value={config.inputMimeType || "application/json"} onChange={(event) => setConfig({ inputMimeType: event.target.value })}><option>application/json</option><option>application/xml</option><option>text/plain</option><option>text/csv</option></select></label>
      <label>Output MIME type<select disabled={!!config.outputs?.length} value={config.outputMimeType || "application/json"} onChange={(event) => {
        const mime = event.target.value, script = String(config.script || "").replace(/output\s+[^\s]+/, `output ${mime}`);
        setConfig({ outputMimeType: mime, script });
      }}><option>application/json</option><option>application/xml</option><option>text/csv</option><option>text/plain</option></select></label>
      <label>Output target<select disabled={!!config.outputs?.length} value={config.outputTarget || "payload"} onChange={(event) => setConfig({ outputTarget: event.target.value })}><option value="payload">Message payload</option><option value="attributes">Message attributes</option><option value="variable">Flow variable</option></select></label>
      {config.outputTarget === "variable" && <label>Variable name<input value={config.outputVariable || "transformResult"} onChange={(event) => setConfig({ outputVariable: event.target.value })} placeholder="transformResult"/></label>}
    </div>
    <XsdStructurePicker label="Source structure" text={selectedSchemaText(schemas.find((schema:any)=>schema.id===config.sourceSchemaId)?.content || (typeof config.sourceSchema === "string" ? config.sourceSchema : ""),config.sourceSchemaText)} onChange={sourceSchemaText=>setConfig({sourceSchemaText})}/>
    {!config.outputs?.length && <XsdStructurePicker label="Target structure" text={selectedSchemaText(schemas.find((schema:any)=>schema.id===config.targetSchemaId)?.content || (typeof config.targetSchema === "string" ? config.targetSchema : ""),config.targetSchemaText)} onChange={targetSchemaText=>setConfig({targetSchemaText})}/>}
    <div className="script_transform-templates"><b>STARTING POINTS</b>{templates.map((template) => <button type="button" disabled={!!config.outputs?.length} key={template.name} onClick={() => { setConfig({ script: template.script, outputMimeType: "application/json", inputMimeType: template.name === "CSV to JSON" ? "text/csv" : config.inputMimeType || "application/json", aiReviewRequired: false }); setStatus(`${template.name} template loaded. Use Map & Test with representative data before Run.`); }}>{template.name}</button>)}</div>
    <label className="script_transform-script"><span>Transform script <i>{config.outputs?.length ? "Multiple targets enabled: edit each output script below" : "runtime executable"}</i></span><textarea readOnly={!!config.outputs?.length} value={config.script || "%mina 2.0\noutput application/json\n---\npayload"} onChange={(event) => setConfig({ script: event.target.value, aiReviewRequired: false })} spellCheck={false}/></label>
    <TransformerFeatures config={config} schemas={schemas} setConfig={setConfig}/>

    {status && <p className="script_transform-status">{status}</p>}
  </section>;
}

export function ScriptTransformTestEditor({ config, schemas, setConfig }: any) {
  const initial = typeof config.sampleInput === "string" ? config.sampleInput : JSON.stringify(config.sampleInput || {}, null, 2);
  const [input, setInput] = useState(initial || "{}");
  const [attributes, setAttributes] = useState(JSON.stringify(config.sampleAttributes || {}, null, 2));
  const [variables, setVariables] = useState(JSON.stringify(config.sampleVariables || config.variables || {}, null, 2));
  const [output, setOutput] = useState(config.lastTestOutput == null ? "" : typeof config.lastTestOutput === "string" ? config.lastTestOutput : JSON.stringify(config.lastTestOutput, null, 2));
  const [state, setState] = useState<"idle" | "running" | "valid" | "error">("idle"), [message, setMessage] = useState("The test uses the same embedded engine as Run and Debug.");
  const run = async () => {
    setState("running"); setMessage("Executing transform script…");
    try {
      const mime = config.streamEnabled ? "application/json" : config.inputMimeType || "application/json";
      const parsed = mime.split(";")[0].trim() === "application/json" ? JSON.parse(input) : input, parsedAttributes = JSON.parse(attributes || "{}"), parsedVariables = JSON.parse(variables || "{}"), response = await fetch("/api/transform-script/test", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ script: config.script, config:{...config,streamEnabled:false,inputMimeType:mime}, schemas, input: parsed, attributes: parsedAttributes, variables: parsedVariables, inputMimeType:mime }) }), result = await response.json();
      if (!response.ok) throw new Error(errorText(result, "Transform test failed"));
      setOutput(result.outputs?.length > 1 ? JSON.stringify({payload:result.output,outputs:result.outputs},null,2) : typeof result.output === "string" ? result.output : JSON.stringify(result.output, null, 2));
      setState("valid"); setMessage(`Valid ${result.version} transform · ${result.mimeType}`); setConfig({ sampleInput: input, sampleAttributes: parsedAttributes, sampleVariables: parsedVariables, lastTestOutput: result.output, outputMimeType: result.mimeType });
    } catch (error: any) { setState("error"); setMessage(error.message || "Transform test failed"); setOutput(""); }
  };
  return <div className="activity-tab script_transform-test">
    <header><FlaskConical/><span><b>Transform · Test</b></span></header>
    <main><section className="script_transform-test-inputs"><label><span>INPUT PAYLOAD · {config.inputMimeType || "application/json"}</span><textarea value={input} onChange={(event) => { setInput(event.target.value); setState("idle"); }} spellCheck={false}/></label><details><summary>Message attributes</summary><textarea aria-label="Sample message attributes" value={attributes} onChange={(event) => { setAttributes(event.target.value); setState("idle"); }} spellCheck={false}/></details><details><summary>Flow variables</summary><textarea aria-label="Sample flow variables" value={variables} onChange={(event) => { setVariables(event.target.value); setState("idle"); }} spellCheck={false}/></details></section><label><span>GENERATED OUTPUT · {config.outputTarget || "payload"}</span><pre>{output || "Run the transform to generate output."}</pre></label></main>
    <footer className={state}><span>{state === "valid" ? <CheckCircle2/> : state === "error" ? <AlertTriangle/> : <FlaskConical/>}{message}</span><button type="button" disabled={state === "running"} onClick={run}>{state === "running" ? "Running…" : "Run transform"}</button></footer>
  </div>;
}

const mapperSourceTypes = ["string", "int", "integer", "long", "short", "byte", "number", "decimal", "double", "float", "boolean", "date", "datetime", "time"];

function MapperSourceTypes({ value, onChange }: {value: unknown; onChange: (value: any) => void}) {
  const [path, setPath] = useState("");
  const [type, setType] = useState("string");
  let entries: Record<string, string> = {};
  let valid = true;
  try {
    const overrides = typeof value === "string" ? JSON.parse(value || "{}") : value || {};
    valid = typeof overrides === "object" && !Array.isArray(overrides) && overrides !== null;
    if (valid) entries = overrides;
  } catch { valid = false; }
  const source = path.trim().replace(/^\$\{(.+)\}$/, "$1");
  return <details><summary>Source type overrides</summary><div className="transform-policy-grid">
    <label>Source path<input value={path} placeholder="input.order.amount" onChange={event => setPath(event.target.value)}/></label>
    <label>Scalar source type<select value={type} onChange={event => setType(event.target.value)}>
      {mapperSourceTypes.map(item => <option key={item}>{item}</option>)}
    </select></label>
    <button type="button" disabled={!valid || !/^[\w@#-]+(?:\[\d+\]|\.[\w@#-]+)*$/.test(source)}
      onClick={() => onChange({...entries, [source]:type})}>Add or update source type</button>
    <button type="button" disabled={!valid || !Object.prototype.hasOwnProperty.call(entries, source)} onClick={() => {
      const next = {...entries}; delete next[source]; onChange(next);
    }}>Remove source type</button>
    {Object.entries(entries).map(([key, item]) => <button type="button" key={key} onClick={() => {setPath(key); setType(item);}}>{key} → {String(item)}</button>)}
    <label>Source type overrides JSON<textarea value={typeof value === "string" ? value : JSON.stringify(value || {}, null, 2)}
      onChange={event => onChange(event.target.value)} spellCheck={false}/></label>
  </div></details>;
}

export function TransformPoliciesEditor({ config, setConfig }: any) {
  const change = (key: string, value: any) => setConfig({ [key]: value });
  return <section className="transform-policies">
    <header><WandSparkles/><span><b>INTEGRATION MAPPING POLICIES</b></span></header>
    <TransformStreamEditor config={config} setConfig={setConfig}/>
    <div className="transform-policy-grid">
      <label>XPath version<select value={config.xpathVersion || "1.0"} onChange={(event) => change("xpathVersion", event.target.value)}><option>1.0</option><option>2.0</option></select></label>
      <label>Null and missing values<select value={config.nullPolicy || "omit"} onChange={(event) => change("nullPolicy", event.target.value)}><option value="omit">Omit target field</option><option value="preserve">Preserve null / xsi:nil</option><option value="empty-string">Emit empty string</option><option value="default">Use configured default</option></select></label>
      <label>Type coercion<select value={config.typeCoercion || "safe"} onChange={(event) => change("typeCoercion", event.target.value)}><option value="strict">Strict schema types</option><option value="safe">Safe automatic coercion</option><option value="off">No coercion</option></select></label>
      <label>Mapping error behavior<select value={config.onMappingError || "fail"} onChange={(event) => change("onMappingError", event.target.value)}><option value="fail">Fail activity</option><option value="skip-field">Skip failed field</option><option value="use-null">Map null and continue</option></select></label>
      <label>Maximum output size (KB)<PropertyField label="Maximum output size (KB)" name="maxOutputSizeKb" type="number" min={0} step={1} empty={0} value={config.maxOutputSizeKb || 0} onChange={value => change("maxOutputSizeKb", typeof value === "number" ? Math.max(0, value) : value)}/></label>
      {config.nullPolicy === "default" && <label>Default null value<PropertyField label="Default null value" name="defaultValue" value={config.defaultValue} onChange={value => change("defaultValue", value)} placeholder="Schema-compatible fallback"/></label>}
      <label className="policy-switch"><input type="checkbox" checked={config.validateOutput !== false} onChange={(event) => change("validateOutput", event.target.checked)}/><span><b>Validate target output</b></span></label>
      <label className="policy-switch"><input type="checkbox" checked={config.trimStrings === true} onChange={(event) => change("trimStrings", event.target.checked)}/><span><b>Trim mapped strings</b></span></label>
      <label className="policy-switch"><input type="checkbox" checked={config.removeEmptyStructures === true} onChange={(event) => change("removeEmptyStructures", event.target.checked)}/><span><b>Remove empty structures</b></span></label>
      <label className="policy-switch"><input type="checkbox" checked={config.copyNil !== false} onChange={(event) => change("copyNil", event.target.checked)}/><span><b>Copy nil semantics</b></span></label>
    </div>
    <details>
      <summary>XML expressions and output</summary>
      <div className="transform-policy-grid">
        <label>XML source<input value={config.xmlSource || ""} placeholder="Defaults to previous activity output" onChange={event => change("xmlSource", event.target.value)}/></label>
        <label>XPath namespaces<textarea value={typeof config.xmlNamespaces === "object" && config.xmlNamespaces ? JSON.stringify(config.xmlNamespaces, null, 2) : config.xmlNamespaces || ""} placeholder={'{"ord":"urn:orders"}'} onChange={event => change("xmlNamespaces", event.target.value)} spellCheck={false}/></label>
        <label>XPath variables<textarea value={typeof config.xmlVariables === "object" && config.xmlVariables ? JSON.stringify(config.xmlVariables, null, 2) : config.xmlVariables || ""} placeholder={'{"minimum":"${input.minimum}"}'} onChange={event => change("xmlVariables", event.target.value)} spellCheck={false}/></label>
        <MapperSourceTypes value={config.sourceTypeOverrides} onChange={value => change("sourceTypeOverrides", value)}/>
        <label className="policy-switch"><input type="checkbox" checked={config.nativeXmlOutput === true} onChange={event => change("nativeXmlOutput", event.target.checked)}/><span><b>Render XML from target XSD</b></span></label>
        <label>Import XSLT binding<input type="file" accept=".xsl,.xslt" onChange={async event => {
          const file = event.target.files?.[0];
          if (file) setConfig({xmlStylesheet: await readTextFile(file), generatedXmlBinding:false});
        }}/></label>
        <label>Runtime XSLT 1.0, 2.0 or 3.0 binding<textarea value={config.xmlStylesheet || ""} onChange={event => setConfig({xmlStylesheet:event.target.value, generatedXmlBinding:false})} spellCheck={false}/></label>
      </div>
      <p>{config.generatedXmlBinding ? "Runtime XSLT is generated from the current visual rules. Editing the stylesheet here switches to a manual binding." : "An XSLT binding executes the stylesheet and produces XML. Clear the binding to execute the visual rules."}</p>
    </details>
  </section>;
}
