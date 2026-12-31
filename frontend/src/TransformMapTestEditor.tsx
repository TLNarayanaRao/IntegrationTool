import { errorText as answerText } from "./apiError";
/** DataCompose Map & Test tab. Loaded on demand so it stays out of the ActivityEditor chunk. */
import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowRight, CheckCircle2, ClipboardCopy, FlaskConical } from "lucide-react";
import { hasXsdDependencies } from "./schemaAssets";
import { selectedSchemaText } from "./xsdSelection";
import TransformationTools, { mappingTestSettings } from "./TransformationTools";
import { dataComposeRuleList } from "./mapperLoopMappings";
import { mappingRuleSummary } from "./mappingRuleSummary";
import { mappingSampleInput } from "./mappingSampleInput";
import { useLookups } from "./LookupResources";
import { mapperXmlSchemaDocuments } from "./ActivityEditor";

type MappingTestDiagnostic = { target?: string; source?: string; message: string; functions?: string[] };

export default function TransformMapTestEditor({ task, config, schemas = [], sources, customFunctions = [], setConfig }: any) {
  const selectedTarget = (schemas.find((schema: any) => schema.id === config.targetSchemaId) ?? schemas.find((schema: any) => schema.name === config.targetSchemaId));
  const selectedSource = (schemas.find((schema: any) => schema.id === config.sourceSchemaId) ?? schemas.find((schema: any) => schema.name === config.sourceSchemaId));
  const targetSchemaText = selectedTarget ? selectedSchemaText(selectedTarget.content, config.targetSchemaText)
    : config.targetSchemaText || (typeof config.targetSchema === "string" ? config.targetSchema : "");
  const sourceSchemaText = selectedSource ? selectedSchemaText(selectedSource.content, config.sourceSchemaText) : config.sourceSchemaText;
  const initialInput = config.sampleInput ?? {};
  const savedInputText = config.sampleInputText ?? (typeof initialInput === "string" && initialInput.trimStart().startsWith("<") ? initialInput : JSON.stringify(initialInput, null, 2));
  const [inputText, setInputText] = useState(savedInputText);
  const [outputText, setOutputText] = useState("");
  const [baseline, setBaseline] = useState<string>();
  const [status, setStatus] = useState<"idle" | "running" | "valid" | "error">("idle");
  const [message, setMessage] = useState("Enter representative input data, then execute the mappings saved in the Input tab.");
  const [diagnostics, setDiagnostics] = useState<MappingTestDiagnostic[]>([]);
  const [copyStatus, setCopyStatus] = useState<"copied" | "manual" | null>(null);
  const errorText = useRef<HTMLTextAreaElement>(null);
  const preview = useRef<AbortController | null>(null);
  useEffect(() => () => preview.current?.abort(), []);
  useEffect(() => {
    if (copyStatus === "manual") {
      errorText.current?.focus();
      errorText.current?.select();
    }
  }, [copyStatus]);
  const mappings = useMemo(() => dataComposeRuleList(config.mappings), [config.mappings]);
  const xmlSchemaDocuments = useMemo(() => hasXsdDependencies(targetSchemaText) || hasXsdDependencies(sourceSchemaText) || config.xmlStylesheet || config.generatedXmlBinding || config.sourceCoercions || config.nativeXmlOutput
    ? {...config.xmlSchemaDocuments, ...mapperXmlSchemaDocuments(schemas)} : undefined,
    [targetSchemaText, sourceSchemaText, config.xmlStylesheet, config.generatedXmlBinding, config.sourceCoercions, config.nativeXmlOutput, config.xmlSchemaDocuments, schemas]);
  const xmlTargetSchemaPath = selectedTarget?.source_path || selectedTarget?.name || config.xmlTargetSchemaPath;
  const interfaceFields = task?.input_schema?.properties;
  const stageInput = interfaceFields && typeof interfaceFields === "object" &&
    ["request", "value", "original", "transactionId"].every(key => key in interfaceFields);
  const lookupTables = useLookups();
  const previewConfig = {...config, sourceSchemaText, xmlSchemaDocuments, xmlTargetSchemaPath,
    sampleSource: stageInput ? { ...config.sampleSource, stageInput: true } : config.sampleSource,
    xmlSourceSchemaPath: selectedSource?.source_path || selectedSource?.name || config.xmlSourceSchemaPath,
    targetSchema: targetSchemaText || config.targetSchema, targetSchemaText};
  const sample = useMemo(() => mappingSampleInput(config, mappings, sourceSchemaText, sources), [config, mappings, sourceSchemaText, sources]);
  const changeInput = (text: string) => {
    preview.current?.abort();
    setBaseline(undefined);
    setDiagnostics([]);
    setCopyStatus(null);
    setInputText(text); setOutputText(""); setStatus("idle"); setMessage("Run the mapping test for this input.");
  };
  const run = async () => {
    preview.current?.abort();
    setBaseline(undefined);
    const controller = new AbortController();
    preview.current = controller;
    setDiagnostics([]);
    setCopyStatus(null);
    setOutputText("");
    setStatus("running"); setMessage("Executing mapping rules and formulas…");
    try {
      const xml = inputText.trimStart().startsWith("<");
      const sample = xml ? {input: inputText} : {inputJson: inputText};
      const settings = mappingTestSettings(previewConfig,lookupTables);
      const functions = [...new Map([...(config.customFunctions || []), ...customFunctions].map((item:any)=>[item.name,item])).values()];
      const response = await fetch("/api/mapper/test", { method: "POST", signal: controller.signal, headers: { "content-type": "application/json" }, body: JSON.stringify({ ...sample, mappings, options: {...settings, customFunctions:functions} }) });
      const result = await response.json();
      if (controller.signal.aborted) return;
      if (!response.ok && result.mappingErrors?.length) {
        const errors: MappingTestDiagnostic[] = result.mappingErrors;
        setDiagnostics(errors);
        setStatus("error");
        setMessage(result.mappingErrorsTruncated ? `Mapping failed. Showing the first ${errors.length} errors.` :
          `Mapping failed with ${errors.length} ${errors.length === 1 ? "error" : "errors"}.`);
        return;
      }
      if (!response.ok) throw new Error(answerText(result, "Mapping test failed"));
      setOutputText(result.outputText ?? (typeof result.output === "string" ? result.output : JSON.stringify(result.output ?? {}, null, 2)));
      setStatus(result.valid === false ? "error" : "valid");
      const recovered = result.mappingErrors || [];
      setDiagnostics([...recovered, ...(result.validationErrors || []).map((message: string) => ({ message }))]);
      const recoveryMessage = recovered.length ? ` The mapping error policy handled ${result.mappingErrorsTruncated ? "at least " : ""}${recovered.length} field ${recovered.length === 1 ? "error" : "errors"}.` : "";
      setMessage((result.valid === false ? "Output validation failed." : config.xmlStylesheet ? "XSLT binding executed successfully." : `${result.mappingCount ?? mappings.length} mapping rule${(result.mappingCount ?? mappings.length) === 1 ? "" : "s"} executed.`) + recoveryMessage);
      if (result.valid !== false) setBaseline(result.outputFormat === "text" ? JSON.stringify(result.output) : result.outputText);
      setConfig({ sampleInput: xml ? inputText : JSON.parse(inputText.replace(/^\uFEFF/, "")), sampleInputText: inputText, lastTestOutput: result.output, lastTestOutputText: result.outputText });
    } catch (error: any) {
      if (controller.signal.aborted) return;
      setStatus("error"); setMessage(error.message || "Mapping test failed"); setOutputText("");
    } finally { if (preview.current === controller) preview.current = null; }
  };
  const report = [message, ...diagnostics.map(({ target, source, message, functions }, index) => [
    `${index + 1}. ${target ? `${target}: ` : ""}${message}`,
    source && `   Source: ${source}`,
    functions?.length && `   Functions: ${functions.join(" → ")}`,
  ].filter(Boolean).join("\n"))].join("\n\n");
  const copyErrors = async () => {
    try {
      await navigator.clipboard.writeText(report);
      setCopyStatus("copied");
    } catch {
      setCopyStatus("manual");
    }
  };
  return <div className="activity-tab transform-map-test">
    <header><FlaskConical/><span><b>DataCompose · Map &amp; Test</b></span><i>{mappings.length} RULE{mappings.length === 1 ? "" : "S"}</i></header>
    <main>
      <section className="map-test-input"><header><span><b>TEST INPUT</b></span>{sample !== undefined && <button type="button" title="Fill in an example with the fields this mapping reads. Reset brings the saved input back." onClick={() => changeInput(JSON.stringify(sample, null, 2))}>Create sample</button>}<button type="button" onClick={() => changeInput(savedInputText)}>Reset</button></header><textarea aria-label="Transform test input" value={inputText} onChange={(event) => changeInput(event.target.value)} spellCheck={false}/></section>
      <section className="map-test-rules"><header><span><b>APPLIED MAPPINGS &amp; FORMULAS</b></span></header><div>{mappings.map((rule: any, index: number) => { const shown = mappingRuleSummary(rule); return <article key={`${rule.target}-${index}`} className={rule.enabled === false ? "disabled" : ""}><em>{index + 1}</em><span><code title={shown.source}>{shown.source}</code><ArrowRight/><b title={rule.target}>{rule.target || "result"}</b><small>{shown.detail}</small></span></article>; })}{!mappings.length && <p>No mappings are saved. Configure target mappings in the Input tab first.</p>}</div></section>
      <section className="map-test-output"><header><span><b>GENERATED OUTPUT</b></span></header><textarea aria-label="Generated mapping output" readOnly spellCheck={false} value={outputText} placeholder="Run the mapping test to generate output."/></section>
    </main>
    {(status === "error" || diagnostics.length > 0) && <section className="mapping-test-diagnostics" aria-label="Mapping test errors">
      <header><b role="alert">{message}</b><button type="button" onClick={() => void copyErrors()}><ClipboardCopy/> Copy errors</button></header>
      {copyStatus === "copied" && <small role="status">Errors copied.</small>}
      {copyStatus === "manual" && <label>Copy the selected error report with Ctrl+C or Command+C.
        <textarea ref={errorText} aria-label="Mapping error report" readOnly value={report}/>
      </label>}
      {diagnostics.length > 0 && <ol>{diagnostics.map(({ target, source, message, functions }, index) => <li key={index}>
        {target && <strong><code>{target}</code></strong>}
        <span>{message}</span>
        {source && <small>Source <code>{source}</code></small>}
        {!!functions?.length && <small>Functions <code>{functions.join(" → ")}</code></small>}
      </li>)}</ol>}
    </section>}
    <TransformationTools config={previewConfig} sampleInputText={inputText} baseline={baseline} setConfig={(patch:any)=>{
      if (Object.keys(patch).some(key=>!["testCases","templateName","templateVersion","templateHistory","contractBaseline"].includes(key))) changeInput(inputText);
      setConfig(patch);
    }} customFunctions={customFunctions}/>
    <footer className={status}><span>{status === "valid" ? <CheckCircle2/> : status === "error" ? <AlertTriangle/> : <FlaskConical/>}<b>{message}</b></span><button type="button" className="run-map-test" disabled={status === "running" || (!mappings.length && !config.xmlStylesheet)} onClick={run}><FlaskConical/>{status === "running" ? "Running…" : "Run mapping test"}</button></footer>
  </div>;
}
