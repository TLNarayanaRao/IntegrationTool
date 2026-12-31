import { useEffect, useId, useMemo, useState } from "react";
import "./function-trial.css";
import samples from "./mapper-function-examples.json";
import { functionBindingSupport } from "./mapper-functions";
import { builtInTrialRequest } from "./mapperEditorTools";
import {
  type BuiltInHelp, type FunctionHelp, type HelpParameter, type InputMode, type TrialInput, type XPathHelp,
  inputParameter, isMore, jsonArguments, jsonInput, maxTrialInputs, objectText, resultKind, shortValue, startInputs, xpathCall, xpathInput,
} from "./functionTrialInputs";

let loading: Promise<FunctionHelp> | undefined;
/** The details file is large, so it is only read when somebody opens a function's help. */
export function useFunctionHelp(): { help?: FunctionHelp; failed: boolean } {
  const [state, setState] = useState<{ help?: FunctionHelp; failed: boolean }>({ failed: false });
  useEffect(() => {
    let active = true;
    loading ||= import("./function-help.json").then(module => module.default as unknown as FunctionHelp);
    loading.then(help => { if (active) setState({ help, failed: false }); },
      () => { loading = undefined; if (active) setState({ failed: true }); });
    return () => { active = false; };
  }, []);
  return state;
}

type Answer = { text: string; kind: string; note?: string };
type Call = { url: string; body: unknown } | { error: string };
type Live = { answer?: Answer; error: string; busy: boolean };

/** Calculates shortly after the last change. A newer change always replaces an older answer. */
function useLiveResult(call: Call, read: (response: any) => Answer): Live {
  const key = JSON.stringify(call);
  const [state, setState] = useState<Live>({ error: "", busy: true });
  useEffect(() => {
    if ("error" in call) { setState({ error: call.error, busy: false }); return; }
    const controller = new AbortController();
    setState(previous => ({ ...previous, busy: true }));
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch(call.url, { method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(call.body) });
        const result = await response.json().catch(() => ({}));
        if (controller.signal.aborted) return;
        if (!response.ok) setState({ error: typeof result.detail === "string" ? result.detail.replace(/^Mapping failed: (?:result: )?/, "") : "The function could not be calculated.", busy: false });
        else setState({ answer: read(result), error: "", busy: false });
      } catch {
        if (!controller.signal.aborted) setState({ error: "The Studio service did not answer. Check that it is running, then change an input to try again.", busy: false });
      }
    }, 300);
    return () => { window.clearTimeout(timer); controller.abort(); };
    // The key holds everything the call depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return state;
}

function ResultBox({ live, call }: { live: Live; call?: string }) {
  return <div className="function-trial-result" role="status" aria-live="polite" aria-busy={live.busy} data-error={live.error ? "" : undefined}>
    {call && <code className="function-trial-call">{call}</code>}
    {live.error ? <><b>Error</b><p>{live.error}</p></> : live.answer ? <>
      <b>Result <small>{live.answer.kind}</small></b>
      <pre>{live.answer.text}</pre>
      {live.answer.note && <p>{live.answer.note}</p>}
    </> : <p>Calculating…</p>}
  </div>;
}

function TrialField({ input, label, type, about, optional, words, onChange, onRemove }: {
  input: TrialInput; label: string; type?: string; about: string; optional: boolean; words: Record<"expression" | "null", string>;
  onChange: (input: TrialInput) => void; onRemove?: () => void;
}) {
  const id = useId(), off = input.mode === "null" || input.mode === "omit";
  const long = input.value.length > 60 || input.value.includes("\n");
  const field = { id, value: off ? "" : input.value, disabled: off, spellCheck: false, "aria-describedby": id + "-about",
    placeholder: input.mode === "omit" ? "left out" : input.mode === "null" ? "no value" : input.mode === "text" ? "empty text" : undefined };
  return <div className="function-trial-field">
    <div className="function-trial-label"><label htmlFor={id}>{label}</label>
      {(type || optional) && <small>{[type, optional ? "optional" : ""].filter(Boolean).join(" · ")}</small>}</div>
    <div className="function-trial-value">
      <select aria-label={`How ${label} is entered`} value={input.mode} onChange={event => onChange({ ...input, mode: event.target.value as InputMode })}>
        <option value="text">Text</option><option value="expression">{words.expression}</option><option value="null">{words.null}</option>
        {(optional || input.mode === "omit") && <option value="omit">Leave out</option>}
      </select>
      {long ? <textarea {...field} rows={3} onChange={event => onChange({ ...input, value: event.target.value })}/>
        : <input {...field} autoComplete="off" onChange={event => onChange({ ...input, value: event.target.value })}/>}
      {onRemove && <button type="button" aria-label={`Remove ${label}`} title="Remove this value" onClick={onRemove}>×</button>}
    </div>
    <p id={id + "-about"}>{about}</p>
  </div>;
}

function Cases({ rows, onPick }: { rows: { call: string; note: string; result: string; error: boolean }[]; onPick: (index: number) => void }) {
  if (!rows.length) return null;
  return <>
    <h3>More examples</h3>
    <p>Select an example to put its values in the box above.</p>
    <ul className="function-trial-cases">{rows.map((row, index) => <li key={index}>
      <button type="button" onClick={() => onPick(index)}>
        <code>{row.call}</code><span data-error={row.error ? "" : undefined}>{row.error ? "Error: " : "= "}{row.result}</span><small>{row.note}</small>
      </button>
    </li>)}</ul>
  </>;
}

const xpathWords = { expression: "Path or expression", null: "No value ()" };
const jsonWords = { expression: "Number, true/false, list or object", null: "No value (null)" };

type XPathEntry = { name: string; args: string[]; example: { args: string[]; expression: string; xml?: string; note?: string; error?: boolean; variable?: boolean; result: string } };

export function XPathTrial({ entry, version }: { entry: XPathEntry; version: string }) {
  const { help, failed } = useFunctionHelp();
  const details: XPathHelp | undefined = help?.xpath[version]?.[`${entry.name}#${entry.args.length}`];
  const { example } = entry, wholeCall = !entry.args.length;
  const [inputs, setInputs] = useState(() => example.args.map(xpathInput));
  const [expression, setExpression] = useState(example.expression);
  const [xml, setXml] = useState<string>(), [properties, setProperties] = useState<string>();
  const usesProperties = entry.name === "project:getMinaProperty", many = entry.name === "concat";
  const labels = inputs.map((_, index) => many ? `value ${index + 1}` : entry.args[index]);
  // These functions read the current element, which their sample provides.
  const sampleXml = xml ?? example.xml ?? help?.xml ?? "";
  const sampleProperties = properties ?? (help ? JSON.stringify(help.properties, null, 2) : "{}");
  const call = useMemo<Call>(() => {
    const written = wholeCall ? (expression.trim() ? { expression } : { error: "Enter an expression." }) : xpathCall(entry.name, labels, inputs, version);
    if ("error" in written) return written;
    const values = usesProperties ? objectText(sampleProperties, "The project properties") : { value: {} };
    if ("error" in values) return values;
    return { url: "/api/mapper/xpath/trial", body: { version, expression: written.expression, xml: sampleXml, properties: values.value } };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wholeCall, expression, inputs, version, sampleXml, sampleProperties, usesProperties, entry.name]);
  const live = useLiveResult(call, response => ({ text: response.result, kind: response.kind, note: response.note }));
  const shown = "body" in call ? (call.body as { expression: string }).expression : undefined;
  return <>
    {details && <><h3>What you get back</h3><p><b className="function-trial-type">{details.output}</b> {details.returns}</p></>}
    <h3>Try it</h3>
    <p>Change a value and the result is calculated right away.</p>
    <div className="function-trial">
      {wholeCall ? <label className="function-help-input">Expression<input value={expression} spellCheck={false} onChange={event => setExpression(event.target.value)}/></label>
        : inputs.map((input, index) => <TrialField key={index} input={input} label={labels[index]} words={xpathWords} optional={false}
          type={(details?.inputs[index] || details?.inputs[details.inputs.length - 1])?.type} about={many ? "A text, number or path to join." : details?.inputs[index]?.about || ""}
          onChange={next => setInputs(current => current.map((item, at) => at === index ? next : item))}
          onRemove={many && inputs.length > 2 ? () => setInputs(current => current.filter((_, at) => at !== index)) : undefined}/>)}
      {many && inputs.length < maxTrialInputs && <button type="button" onClick={() => setInputs(current => [...current, { mode: "text", value: "" }])}>Add a value</button>}
      {usesProperties && <label className="function-help-input">Project properties for this test
        <textarea rows={4} value={sampleProperties} spellCheck={false} onChange={event => setProperties(event.target.value)}/></label>}
      <ResultBox live={live} call={shown}/>
      <details className="function-trial-xml" open={!!example.xml}><summary>Sample XML that paths read</summary>
        <textarea aria-label="Sample XML" rows={4} value={sampleXml} spellCheck={false} onChange={event => setXml(event.target.value)}/></details>
    </div>
    {example.note && <p>{example.note}</p>}
    {details && <Cases rows={details.cases.map(item => ({ call: item.expression, note: item.note, result: item.result, error: item.kind === "error" }))}
      onPick={index => {
        const picked = details.cases[index];
        if (wholeCall || !picked.args.length) setExpression(picked.expression); else setInputs(picked.args.map(xpathInput));
        if (picked.expression.includes("/orders")) setXml(help!.xml);
        if (usesProperties) setProperties(undefined);
      }}/>}
    {failed && <p role="alert">The examples could not be loaded. Close this window and open it again.</p>}
  </>;
}

type Sample = { args: unknown[]; result: unknown; variable?: boolean; lookupTables?: unknown };

function JsonInputs({ name, parameters, inputs, setInputs }: {
  name: string; parameters: HelpParameter[]; inputs: TrialInput[]; setInputs: (change: (current: TrialInput[]) => TrialInput[]) => void;
}) {
  const more = parameters.some(isMore), needed = more ? Math.max(1, parameters.filter(item => !item.optional && !isMore(item)).length) : 0;
  return <>
    {inputs.map((input, index) => {
      const parameter = inputParameter(name, parameters, index, inputs.length);
      return <TrialField key={index} input={input} label={parameter.name} about={parameter.about} optional={parameter.optional && !more} words={jsonWords}
        onChange={next => setInputs(current => current.map((item, at) => at === index ? next : item))}
        onRemove={more && inputs.length > needed ? () => setInputs(current => current.filter((_, at) => at !== index)) : undefined}/>;
    })}
    {more && inputs.length < maxTrialInputs && <button type="button" onClick={() => setInputs(current => [...current, { mode: "text", value: "" }])}>Add a value</button>}
    {!parameters.length && <p>This function takes no values.</p>}
  </>;
}

const readJson = (response: any): Answer => {
  const output = response?.output, value = output && typeof output === "object" && !Array.isArray(output) ? output.result : output;
  return { text: JSON.stringify(value === undefined ? null : value, null, 2), kind: resultKind(value) };
};

/** Without the details file the names in the signature still make usable inputs. */
const signatureParameters = (signature: string): HelpParameter[] =>
  signature.slice(signature.indexOf("(") + 1, signature.lastIndexOf(")")).split(",").map(label => label.trim()).filter(Boolean)
    .map(label => ({ name: label.replace(/\?$/, ""), optional: label.endsWith("?"), about: "" }));

function BuiltInTrial({ name, signature, sample }: { name: string; signature: string; sample: Sample }) {
  const { help, failed } = useFunctionHelp();
  const details: BuiltInHelp | undefined = help?.builtin[name];
  const parameters = useMemo(() => details?.parameters || signatureParameters(signature), [details, signature]);
  const [inputs, setInputs] = useState(() => startInputs(signatureParameters(signature), sample.args));
  const [tables, setTables] = useState(() => sample.lookupTables ? JSON.stringify(sample.lookupTables, null, 2) : "");
  const read = jsonArguments(inputs, index => inputParameter(name, parameters, index, inputs.length).name);
  const lookups = objectText(tables, "The lookup tables");
  const prepared = "error" in read ? read : "error" in lookups ? lookups : builtInTrialRequest(name, JSON.stringify(read.values), lookups.value);
  const live = useLiveResult("error" in prepared ? prepared : { url: "/api/mapper/test", body: prepared.body }, readJson);
  return <>
    {details && <><h3>What you get back</h3><p>{details.returns}</p></>}
    <h3>Try it</h3>
    <p>Change a value and the result is calculated right away.</p>
    <div className="function-trial">
      <JsonInputs name={name} parameters={parameters} inputs={inputs} setInputs={setInputs}/>
      {!!sample.lookupTables && <label className="function-help-input">Lookup tables for this test
        <textarea rows={4} value={tables} spellCheck={false} onChange={event => setTables(event.target.value)}/></label>}
      <ResultBox live={live} call={"values" in read ? `${name}(${read.values.map(value => shortValue(value, 80)).join(", ")})` : undefined}/>
    </div>
    {sample.variable && <p>The result varies each time the function runs.</p>}
    {details && <Cases rows={details.cases.map(item => ({ call: `${name}(${item.args.map(value => shortValue(value)).join(", ")})`, note: item.note,
      result: item.error ?? shortValue(item.result, 240), error: item.error !== undefined }))}
      onPick={index => setInputs(startInputs(parameters, details.cases[index].args))}/>}
    {failed && <p role="alert">The examples could not be loaded. Close this window and open it again.</p>}
  </>;
}

export function BuiltInExample({ name, signature }: { name: string; signature: string }) {
  const sample = (samples as Record<string, Sample>)[name];
  if (!sample) return null;
  return <>
    {signature.includes("?") && <p>A question mark marks an optional value.</p>}
    <BuiltInTrial name={name} signature={signature} sample={sample}/>
    <h3>XSLT bindings</h3>
    <p>{functionBindingSupport(name)}</p>
  </>;
}

type ProjectFunction = { name: string; parameters: string[]; expression: string };

export function ProjectTrial({ definition, functions }: { definition: ProjectFunction; functions: ProjectFunction[] }) {
  const { name, expression } = definition;
  const parameters = useMemo(() => definition.parameters.map(label => ({ name: label, optional: false, about: "" })), [definition.parameters]);
  const [inputs, setInputs] = useState(() => definition.parameters.map(() => jsonInput("")));
  const read = jsonArguments(inputs, index => parameters[index].name);
  const call: Call = "error" in read ? read : { url: "/api/mapper/test", body: {
    inputJson: JSON.stringify(read.values), options: { customFunctions: functions, nullPolicy: "keep" },
    mappings: [{ target: "result", source: `custom:${name}(${parameters.map((_, index) => "${input[" + (index + 1) + "]}").join(", ")})` }] } };
  const live = useLiveResult(call, readJson);
  return <>
    <h3>Function body</h3>
    <pre>{expression}</pre>
    <h3>Try it</h3>
    <p>Change a value and the result is calculated right away.</p>
    <div className="function-trial">
      <JsonInputs name={name} parameters={parameters} inputs={inputs} setInputs={setInputs}/>
      <ResultBox live={live} call={"values" in read ? `${name}(${read.values.map(value => shortValue(value, 80)).join(", ")})` : undefined}/>
    </div>
  </>;
}
