// WSDL of a SOAP activity: load a document, choose an operation, copy a sample message.
import { useEffect, useRef, useState } from "react";
import { ClipboardCopy, FileUp, Trash2 } from "lucide-react";
import "./wsdl-panel.css";

type Operation = { service: string; port: string; endpoint: string; soapVersion: string; name: string; style: string; soapAction: string; documentation: string; sampleRequest: string; sampleResponse: string };
type Description = { source: string; operations: Operation[]; error: string };
const LIMIT = 8 * 1024 * 1024;

/** Settings that an operation chosen from the WSDL supplies. */
export const operationSettings = (operation: Operation, service: boolean) => ({
  serviceName: operation.service, operationName: operation.name,
  ...(service ? {} : { soapVersion: operation.soapVersion, soapAction: operation.soapAction }),
});

export default function WsdlPanel({ config, setConfig }: { config: any; setConfig: (change: any) => void }) {
  const service = config.operation === "service";
  const picker = useRef<HTMLInputElement>(null);
  const content = String(config.wsdlContent || ""), path = String(config.wsdl || "");
  const source = content || path;
  const [description, setDescription] = useState<Description>({ source: "", operations: [], error: "" });
  const [status, setStatus] = useState("");
  // A path that comes from an environment property is only known when the application runs.
  const readable = !!source && !(!content && path.includes("${"));
  useEffect(() => {
    if (!readable) return;
    const request = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch("/api/wsdl/describe", { method: "POST", signal: request.signal, headers: { "content-type": "application/json" }, body: JSON.stringify({ wsdlContent: content, wsdl: path }) });
        const result = await response.json();
        if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "The WSDL cannot be read");
        setDescription({ source, operations: result.operations, error: "" });
      } catch (error: any) {
        if (!request.signal.aborted) setDescription({ source, operations: [], error: error.message || "The WSDL cannot be read" });
      }
    }, 300);
    return () => { window.clearTimeout(timer); request.abort(); };
  }, [content, path, source, readable]);
  const current = readable && description.source === source;
  const operations = current ? description.operations : [];
  const chosen = operations.findIndex(item => item.name === config.operationName && (!config.serviceName || item.service === config.serviceName) && (service || !config.soapVersion || item.soapVersion === config.soapVersion));
  const operation = operations[chosen];
  const load = async (file?: File) => {
    if (!file) return;
    if (file.size > LIMIT) { setStatus("The WSDL is larger than 8 MB. Enter its file path instead."); return; }
    // Bytes keep a declared encoding readable: decode as the XML declaration says.
    const bytes = new Uint8Array(await file.arrayBuffer());
    const declared = new TextDecoder("latin1").decode(bytes.slice(0, 200)).match(/encoding\s*=\s*["']([\w.-]+)["']/i)?.[1];
    const mark = bytes[0] === 0xff && bytes[1] === 0xfe ? "utf-16le" : bytes[0] === 0xfe && bytes[1] === 0xff ? "utf-16be" : declared || "utf-8";
    let text = "";
    try { text = new TextDecoder(mark).decode(bytes); } catch { text = new TextDecoder().decode(bytes); }
    setStatus("");
    setConfig({ wsdlContent: text, wsdl: "" });
  };
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); setStatus("Copied."); } catch { setStatus("Copying was refused. Select the text and copy it."); }
  };
  return <section className="wsdl-panel" aria-label="WSDL">
    <header><b>WSDL</b><span>{content ? "Kept in this project" : path ? path : "Not selected"}</span>
      <button type="button" onClick={() => picker.current?.click()}><FileUp/> {content ? "Replace" : "Load WSDL file"}</button>
      {content && <button type="button" onClick={() => { setStatus(""); setConfig({ wsdlContent: "" }); }}><Trash2/> Remove</button>}
      <input ref={picker} type="file" hidden accept=".wsdl,.xml,text/xml,application/xml" aria-label="WSDL file" onChange={event => { void load(event.target.files?.[0]); event.target.value = ""; }}/>
    </header>
    {readable && !current && <p role="status">Reading the WSDL...</p>}
    {current && description.error && <p role="alert">{description.error}</p>}
    {!!operations.length && <label>Operation
      <select value={chosen} onChange={event => { const next = operations[Number(event.target.value)]; if (next) { setStatus(""); setConfig(operationSettings(next, service)); } else setConfig({ operationName: "" }); }}>
        <option value={-1}>{config.operationName && chosen < 0 ? `${config.operationName} (not in this WSDL)` : service ? "All operations" : "Select an operation"}</option>
        {service && config.operationName && chosen < 0 && <option value={-2}>All operations</option>}
        {operations.map((item, index) => <option key={index} value={index}>{item.name} · {item.service} / {item.port} · SOAP {item.soapVersion}</option>)}
      </select>
    </label>}
    {operation && <>
      {operation.documentation && <p>{operation.documentation}</p>}
      <dl>
        <div><dt>Address</dt><dd>{operation.endpoint || "None"}{!service && !config.url && !config.resourceId && operation.endpoint ? " (used by this activity)" : ""}</dd></div>
        <div><dt>SOAP action</dt><dd>{operation.soapAction || "None"}</dd></div>
        <div><dt>Style</dt><dd>{operation.style}</dd></div>
      </dl>
      {([["Sample request", operation.sampleRequest], ["Sample reply", operation.sampleResponse]] as const).filter(([, text]) => text).map(([title, text]) => <details key={title} open={title === "Sample request"}>
        <summary>{title}</summary>
        <button type="button" onClick={() => void copy(text)}><ClipboardCopy/> Copy</button>
        <pre tabIndex={0}>{text}</pre>
      </details>)}
    </>}
    {status && <p role="status">{status}</p>}
  </section>;
}
