import { useId, useState } from "react";
import { Braces, Download, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { JSON_LINES_MAX_BYTES, validateJsonLines } from "./dataToolHelpers";
import "./developer-tools.css";

export default function JsonLinesValidator({ onClose, onDownload, initialInput }: {
  initialInput?: string;
  onClose: () => void;
  onDownload: (blob: Blob, filename: string) => void;
}) {
  const title = useId();
  const [source, setSource] = useState(initialInput ?? "");
  const [ignoreBlank, setIgnoreBlank] = useState(false);
  const [objectsOnly, setObjectsOnly] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ReturnType<typeof validateJsonLines>>();
  const [error, setError] = useState("");

  function reset() { setResult(undefined); setError(""); }
  async function load(file: File) {
    reset();
    if (file.size > JSON_LINES_MAX_BYTES) { setError("Use a JSON Lines file of up to 2 MiB."); return; }
    setLoading(true);
    try { setSource(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await file.arrayBuffer())); }
    catch { setError("The file could not be read as UTF-8."); }
    finally { setLoading(false); }
  }

  function validate() {
    reset();
    try { setResult(validateJsonLines(source, { ignoreBlank, objectsOnly })); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Unable to validate this file."); }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Braces aria-hidden="true"/><h2 id={title}>JSON Lines Validator</h2>
      <button type="button" aria-label="Close JSON Lines Validator" onClick={onClose}><X aria-hidden="true"/></button></header>
    <form onSubmit={event => { event.preventDefault(); if (!loading) validate(); }}>
      <main>
        <fieldset disabled={loading}>
          <label>JSON Lines input<textarea autoFocus rows={7} value={source} spellCheck={false}
            onChange={event => { setSource(event.target.value); reset(); }}/></label>
          <label className="developer-tool-wide">Load UTF-8 file<input type="file" accept=".jsonl,.ndjson,.json,.txt" onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void load(file);
          }}/></label>
          <div><label><span><input type="checkbox" checked={ignoreBlank} onChange={event => { setIgnoreBlank(event.target.checked); reset(); }}/> Ignore blank lines</span></label></div>
          <div><label><span><input type="checkbox" checked={objectsOnly} onChange={event => { setObjectsOnly(event.target.checked); reset(); }}/> Require JSON objects</span></label></div>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {result && <>
          <p role="status">{result.valid.toLocaleString()} valid · {result.invalid.toLocaleString()} invalid · {result.blanks.toLocaleString()} blank lines skipped</p>
          {result.issues.length > 0 && <table aria-label="Invalid JSON Lines records">
            <thead><tr><th scope="col">Line</th><th scope="col">Issue</th></tr></thead>
            <tbody>{result.issues.map(issue => <tr key={issue.line}><th scope="row">{issue.line}</th><td>{issue.message}</td></tr>)}</tbody>
          </table>}
          {result.invalid > result.issues.length && <small>Showing the first {result.issues.length} invalid lines.</small>}
        </>}
      </main>
      <footer><button type="button" onClick={onClose}>Close</button>
        {!!result?.valid && <button type="button" onClick={() => onDownload(new Blob([result.output], { type: "application/x-ndjson" }), "valid-records.jsonl")}>
          <Download aria-hidden="true"/> Download valid lines</button>}
        <button type="submit" className="primary" disabled={loading || !source}>{loading ? "Reading file…" : "Validate lines"}</button>
      </footer>
    </form>
  </section></ModalLayer>;
}
