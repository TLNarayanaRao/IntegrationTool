import { useId, useState, type ReactNode } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { CSV_PREVIEW_LIMIT, inspectHttpUrl, previewDelimited } from "./dailyToolHelpers";
import "./developer-tools.css";

export function ToolDialog({ title, action, run, onClose, disabled, children }: {
  title: string; action: string; run: () => void; onClose: () => void; disabled: boolean; children: ReactNode;
}) {
  const id = useId();
  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={id}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><h2 id={id}>{title}</h2><button type="button" aria-label={`Close ${title}`} onClick={onClose}><X aria-hidden="true"/></button></header>
    <form onSubmit={event => { event.preventDefault(); if (!disabled) run(); }}>
      <main>{children}</main><footer><button type="button" onClick={onClose}>Close</button>
        <button type="submit" className="primary" disabled={disabled}>{action}</button></footer>
    </form>
  </section></ModalLayer>;
}

export function UrlInspector({ onClose, initialInput }: { initialInput?: string; onClose: () => void }) {
  const [input, setInput] = useState(initialInput ?? "");
  const [result, setResult] = useState<ReturnType<typeof inspectHttpUrl>>();
  const [error, setError] = useState("");
  return <ToolDialog title="URL Inspector" action="Inspect URL" disabled={!input.trim()} onClose={onClose} run={() => {
    try { setResult(inspectHttpUrl(input)); setError(""); }
    catch (reason) { setResult(undefined); setError((reason as Error).message); }
  }}>
    <label>HTTP or HTTPS URL<input autoFocus spellCheck={false} value={input} onChange={event => {
      setInput(event.target.value); setResult(undefined); setError("");
    }}/></label>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <table aria-label="URL components"><tbody>{result.parts.map(([name, value]) => <tr key={name}>
        <th scope="row">{name}</th><td>{value || "—"}</td></tr>)}</tbody></table>
      <h3>Decoded query parameters</h3>
      {result.parameters.length ? <table aria-label="Decoded query parameters"><thead><tr><th scope="col">Name</th><th scope="col">Value</th></tr></thead>
        <tbody>{result.parameters.slice(0, 200).map(([name, value], index) => <tr key={index}><td>{name}</td><td>{value}</td></tr>)}</tbody></table>
        : <p>No query parameters.</p>}
      {result.parameters.length > 200 && <small>Showing the first 200 of {result.parameters.length} query parameters.</small>}
    </>}
  </ToolDialog>;
}

export function CsvPreview({ onClose, initialInput }: { initialInput?: string; onClose: () => void }) {
  const [input, setInput] = useState(initialInput ?? "");
  const [delimiter, setDelimiter] = useState<"," | ";" | "\t">(",");
  const [result, setResult] = useState<ReturnType<typeof previewDelimited>>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const reset = () => { setResult(undefined); setError(""); };
  return <ToolDialog title="CSV Preview" action={loading ? "Reading file…" : "Preview records"} disabled={loading || !input} onClose={onClose} run={() => {
    reset();
    try { setResult(previewDelimited(input, delimiter)); }
    catch (reason) { setError((reason as Error).message); }
  }}>
    <fieldset disabled={loading}>
      <label>Delimited text<textarea autoFocus rows={6} spellCheck={false} value={input} onChange={event => { setInput(event.target.value); reset(); }}/></label>
      <label>Delimiter<select value={delimiter} onChange={event => { setDelimiter(event.target.value as typeof delimiter); reset(); }}>
        <option value=",">Comma</option><option value=";">Semicolon</option><option value={"\t"}>Tab</option>
      </select></label>
      <label>Load UTF-8 file<input type="file" accept=".csv,.tsv,.txt" onChange={async event => {
        const file = event.currentTarget.files?.[0]; event.currentTarget.value = "";
        if (!file) return;
        reset();
        if (file.size > CSV_PREVIEW_LIMIT) { setError("Choose a file of up to 2 MiB."); return; }
        setLoading(true);
        try { setInput(new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer())); }
        catch { setError("Unable to read the file as UTF-8."); }
        finally { setLoading(false); }
      }}/></label>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p role="status">{result.truncated ? "Showing the first 100 records." : `${result.rows.length} records`}</p>
      {!!result.rows.length && <div style={{ overflowX: "auto" }}><table aria-label="Delimited records">
        <thead><tr><th scope="col">Source line</th>{Array.from({ length: Math.max(...result.rows.map(row => row.fields.length)) }, (_, index) =>
          <th scope="col" key={index}>Field {index + 1}</th>)}</tr></thead>
        <tbody>{result.rows.map(row => <tr key={row.line}><th scope="row">{row.line}</th>{row.fields.map((field, index) => <td key={index} style={{ whiteSpace: "pre-wrap" }}>{field}</td>)}</tr>)}</tbody>
      </table></div>}
    </>}
  </ToolDialog>;
}
