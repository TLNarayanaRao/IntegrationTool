import { errorText } from "./apiError";
import {useState} from 'react';
import {useLookups} from './LookupResources';
import { studioObjectName } from './studioObjectName';
import './transformation-tools.css';

// Keep saved test data and past outputs out of preview and suite requests.
export function mappingTestSettings(config: Record<string, any>, tables: Record<string,unknown> = {}) {
  const settings = {...config};
  for (const key of ['testCases', 'templateHistory', 'sampleInput', 'sampleInputText', 'lastTestOutput', 'lastTestOutputText']) {
    delete settings[key];
  }
  if(Object.keys(tables).length)settings.lookupTables={...tables,...config.lookupTables};
  return settings;
}

async function post(path: string, body: any) {
  const response = await fetch(`/api/mapper/${path}`, {method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(errorText(result, 'Transformation operation failed'));
  return result;
}

// An imported or restored version replaces every mapping setting, also the ones it does not have.
export const templateSettings = (result: any) => ({
  ...Object.fromEntries((result.absent || []).map((key:string)=>[key,undefined])),
  ...result.config, targetSchemaId:'', sourceSchemaId:'', templateName:studioObjectName(result.name), templateVersion:result.version,
});

const sampleText = (value: unknown) => typeof value === 'string' && value.trimStart().startsWith('<')
  ? value : JSON.stringify(value ?? null, null, 2);

export default function TransformationTools({config, sampleInputText, setConfig, customFunctions = [], baseline}: any) {
  const currentSample = sampleInputText ?? config.sampleInputText ?? sampleText(config.sampleInput ?? {});
  const [name, setName] = useState('Regression-case'), [input, setInput] = useState(currentSample);
  const [expected, setExpected] = useState('');
  const [expectFailure, setExpectFailure] = useState(false), [expectedError, setExpectedError] = useState('');
  const lookupTables = useLookups();
  const [templateName, setTemplateName] = useState(config.templateName || 'Transformation'), [version, setVersion] = useState(config.templateVersion || '1.0.0');
  const [report, setReport] = useState<any>(null), [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const cases = config.testCases || [];
  const [loadedCase, setLoadedCase] = useState<any>(null);
  const caseNameAt = (index:number) => cases[index]?.name || `Case ${index + 1}`;
  const current = () => ({...config, customFunctions:[...new Map([...(config.customFunctions || []), ...customFunctions].map((item:any)=>[item.name,item])).values()]});
  const runCases = (indices:number[]) => run(async()=>{
    setReport(null);
    if (!indices.length || indices.some(index=>!cases[index])) throw new Error('The cases changed. Run the saved suite again.');
    const selected = indices.map(index=>({...cases[index],name:caseNameAt(index)}));
    const settings = mappingTestSettings(current(),lookupTables);
    const result = await post('suite',{config:settings,cases:selected});
    setReport({...result,failedIndices:indices.filter((_,index)=>!result.results[index]?.passed)});
  });
  const schemaOf = (value:any) => value.targetSchema && Object.keys(value.targetSchema).length ? value.targetSchema : value.targetSchemaText;
  const run = async (operation: () => Promise<void>) => {
    setBusy(true); setMessage('');
    try {await operation();} catch (error: any) {setMessage(error.message);} finally {setBusy(false);}
  };
  const capture = () => {
    try {
      const caseName = studioObjectName(name);
      if (!caseName) throw new Error('Enter a case name');
      const matches = cases.filter((_:any,index:number)=>studioObjectName(caseNameAt(index)) === caseName);
      if (matches.length > 1 && !matches.includes(loadedCase)) throw new Error('Several cases share this name. Load the case to update or choose a unique name.');
      const replace = matches.includes(loadedCase) ? loadedCase : matches[0];
      if (cases.length >= 200 && !replace) throw new Error('A suite supports up to 200 cases');
      const xmlSample = input.trimStart().startsWith('<');
      if (input.length > 65536 || (!expectFailure && expected.length > 65536)) throw new Error('Sample input and expected output can each hold up to 65,536 characters.');
      if (!xmlSample) JSON.parse(input.replace(/^\uFEFF/,''));
      if (expectFailure && !expectedError.trim()) throw new Error('Enter the text expected in the mapping or validation error.');
      const xmlExpected = expected.trimStart().startsWith('<');
      if (!expectFailure && !xmlExpected) JSON.parse(expected.replace(/^\uFEFF/,''));
      const next = {
        name: caseName,
        ...(xmlSample ? {input} : {inputJson:input}),
        ...(expectFailure ? {expectedError:expectedError.trim()} : xmlExpected ? {expectedXml:expected} : {expectedJson:expected}),
      };
      setConfig({testCases:replace ? cases.map((item:any)=>item===replace ? next : item) : [...cases,next]});
      setLoadedCase(next);
      setReport(null);
      setMessage('Case saved. Expected output is kept separately from generated output.');
    } catch (error:any) {setMessage(error.message);}
  };
  const loadCase = (item: any, index:number) => {
    setLoadedCase(item);
    setName(caseNameAt(index));
    setInput(item.inputJson ?? sampleText(item.input));
    setExpected(item.expectedXml ?? item.expectedJson ?? JSON.stringify(item.expected ?? null, null, 2));
    setExpectFailure(typeof item.expectedError === 'string');
    setExpectedError(item.expectedError ?? '');
  };
  const exportTemplate = () => run(async () => {
    const asset = await post('template', {config:current(), name:studioObjectName(templateName), version});
    const existing = (config.templateHistory || []).find((item:any)=>item.name===asset.name && item.version===asset.version);
    if(existing && existing.sha256 !== asset.sha256) throw new Error('This template version already exists with different content. Increase its version.');
    const history = [...(config.templateHistory || []).filter((item:any) => item.name !== asset.name || item.version !== asset.version), asset].slice(-20);
    setConfig({templateHistory:history, templateName:asset.name, templateVersion:asset.version});
    const url = URL.createObjectURL(new Blob([JSON.stringify(asset, null, 2)], {type:'application/json'}));
    const link = document.createElement('a'); link.href = url; link.download = `${asset.name.replace(/[^\w-]/g,'-')}-${asset.version.replace(/[^\w.-]/g,'-')}.mtemplate.json`; link.click(); URL.revokeObjectURL(url);
    setMessage('Versioned template exported with its schemas, mappings, tables and test cases.');
  });
  const importTemplate = (file?: File) => {
    if (!file) return;
    return run(async () => {
      if (file.size > 2 * 1024 * 1024) throw new Error('Template exceeds 2 MB');
      const asset = JSON.parse(await file.text());
      const result = await post('template', {asset});
      const impact = await post('schema-impact', {previous:schemaOf(config), current:schemaOf(result.config), mappings:config.mappings});
      const importedName = studioObjectName(result.name);
      setConfig(templateSettings(result));
      setTemplateName(importedName); setVersion(result.version); setReport({schemaImpact:impact});
      setMessage('Template imported. Review the schema impact and run its saved tests.');
    });
  };
  return <section className="transformation-tools">
    <details><summary>Saved transformation tests · {cases.length}</summary>
      <label>Case name<input value={name} onChange={event=>setName(event.target.value)}/></label>
      <label className="transformation-test-expect-error"><input type="checkbox" checked={expectFailure} onChange={event=>setExpectFailure(event.target.checked)}/> Expect a mapping or validation error</label>
      <button type="button" disabled={busy} onClick={()=>setInput(currentSample)}>Use current test input</button>
      {!expectFailure && <button type="button" disabled={busy || baseline === undefined} onClick={()=>{setInput(currentSample);setExpected(baseline);setMessage('Current input and output captured. Review both before saving.');}}>Use current input and generated output</button>}
      <div className="transformation-test-pair">
        <label>Input JSON or XML<textarea aria-label="Regression input JSON or XML" value={input} onChange={event=>setInput(event.target.value)}/></label>
        {expectFailure
          ? <label>Error message contains<input maxLength={512} value={expectedError} onChange={event=>setExpectedError(event.target.value)}/></label>
          : <label>Expected output JSON or XML<textarea aria-label="Regression expected JSON or XML" value={expected} onChange={event=>setExpected(event.target.value)}/></label>}
      </div>
      <button type="button" disabled={busy} onClick={capture}>Save case</button>
      <button type="button" disabled={busy || !cases.length} onClick={()=>runCases([...cases.keys()])}>Run saved suite</button>
      {report?.failedIndices?.length > 0 && <button type="button" disabled={busy} onClick={()=>runCases(report.failedIndices)}>Rerun failed cases</button>}
      {cases.map((item:any,index:number)=><div className="transformation-case" key={index}><b>{caseNameAt(index)}{item.expectedError ? ' · Expected error' : item.expectedXml ? ' · XML' : ''}</b><button type="button" disabled={busy} onClick={()=>runCases([index])}>Run case</button><button type="button" disabled={busy} onClick={()=>loadCase(item,index)}>Load</button><button type="button" disabled={busy} onClick={()=>{setConfig({testCases:cases.filter((_:any,i:number)=>i!==index)});setReport(null);}}>Delete</button></div>)}
    </details>
    <details><summary>Execution limits</summary>
      {[['maxIterations','Maximum evaluation steps',10000000],['maxExecutionMs','Execution limit (ms)',30000],['maxOutputSizeKb','Output limit (KB)',0]].map(([key,label,fallback])=><label key={String(key)}>{label}<input type="number" min={key==='maxOutputSizeKb'?0:1} value={config[String(key)] ?? fallback} onChange={event=>{const value=Number(event.target.value); if(Number.isInteger(value)&&value>=(key==='maxOutputSizeKb'?0:1))setConfig({[String(key)]:value});}}/></label>)}
    </details>
    <details><summary>Versioned templates and schema changes</summary>
      <label>Template name<input value={templateName} onChange={event=>setTemplateName(event.target.value)}/></label><label>Version<input value={version} onChange={event=>setVersion(event.target.value)}/></label>
      <button type="button" disabled={busy} onClick={exportTemplate}>Export template</button><label>Import template<input type="file" accept=".json" disabled={busy} onChange={event=>{void importTemplate(event.target.files?.[0]);event.target.value='';}}/></label>
      <button type="button" onClick={()=>{setConfig({contractBaseline:schemaOf(config)});setMessage('Contract baseline captured.');}}>Capture contract baseline</button>
      <button type="button" disabled={busy || !config.contractBaseline} onClick={()=>run(async()=>setReport({schemaImpact:await post('schema-impact',{previous:config.contractBaseline,current:schemaOf(config),mappings:config.mappings})}))}>Compare contract</button>
      {(config.templateHistory || []).map((asset:any,index:number)=><div className="transformation-case" key={index}><b>{asset.name} · {asset.version}</b><button type="button" disabled={busy} onClick={()=>run(async()=>{const result=await post('template',{asset});setConfig(templateSettings(result));setTemplateName(result.name);setVersion(result.version);setMessage('Template version restored. Run saved tests before deployment.');})}>Restore</button></div>)}
    </details>
    {message && <p role="status">{message}</p>}
    {report?.results && <div className="transformation-results" role="status"><b>{report.passed?'Selected tests passed':'Selected tests failed'} · {report.count} cases</b>{report.results.map((item:any,index:number)=><article className={item.passed?'valid':'invalid'} key={index}><b>{item.name} · {item.passed?'passed':'failed'}</b>{item.error && <p>{item.error}</p>}{item.validationErrors?.map((error:string)=><p key={error}>{error}</p>)}{item.differences?.map((difference:any,i:number)=><p key={i}><code>{difference.path}</code> · {difference.kind}: expected {JSON.stringify(difference.expected)}, received {JSON.stringify(difference.actual)}</p>)}{item.differencesTruncated && <small>Showing the first 100 differences.</small>}</article>)}</div>}
    {report?.schemaImpact && <pre aria-label="Schema change report">{JSON.stringify(report.schemaImpact,null,2)}</pre>}
  </section>;
}
