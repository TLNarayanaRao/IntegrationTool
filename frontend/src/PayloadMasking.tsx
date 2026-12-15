import { useId, useState } from "react";
import { Copy, Download, Shield, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { maskJson, MAX_MASK_PAYLOAD_BYTES } from "./jsonMasker";
import "./developer-tools.css";

export default function PayloadMasking({ onClose, onDownload, initial }: { initial?: { input: string; selector: string };
  onClose: () => void;
  onDownload: (blob: Blob, filename: string) => void;
}) {
  const title = useId();
  const [source, setSource] = useState(initial?.input ?? "");
  const [selectors, setSelectors] = useState(initial?.selector ?? "");
  const [replacement, setReplacement] = useState('"REDACTED"');
  const [result, setResult] = useState<ReturnType<typeof maskJson>>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const unmatched = result?.paths.filter(path => !path.count) ?? [];

  function clearResult() {
    setResult(undefined);
    setError("");
    setNotice("");
  }

  async function loadFile(file: File) {
    clearResult();
    if (file.size > MAX_MASK_PAYLOAD_BYTES) { setError("Choose a JSON file of up to 2 MiB."); return; }
    setLoading(true);
    try { setSource(new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer())); }
    catch { setError("Unable to read this file as UTF-8 text."); }
    finally { setLoading(false); }
  }

  function preview() {
    clearResult();
    try { setResult(maskJson(source, selectors, replacement)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Unable to mask this payload."); }
  }

  async function copyMaskedJson(output: string) {
    try { await navigator.clipboard.writeText(output); setNotice("Copied masked JSON."); }
    catch { setNotice("Clipboard unavailable. Select the preview to copy it, or download the file."); }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Shield aria-hidden="true"/><h2 id={title}>Payload Masking</h2>
      <button type="button" aria-label="Close Payload Masking" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <form onSubmit={event => { event.preventDefault(); if (!loading) preview(); }}>
      <main>
        <fieldset disabled={loading}>
          <label>JSON payload<textarea autoFocus rows={5} value={source} onChange={event => { setSource(event.target.value); clearResult(); }}/></label>
          <label className="developer-tool-wide">Load JSON file<input type="file" accept="application/json,.json" onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void loadFile(file);
          }}/></label>
          <label>Field paths, one per line<textarea rows={3} value={selectors} placeholder="/orders/*/email" spellCheck={false}
            onChange={event => { setSelectors(event.target.value); clearResult(); }}/>
            <small>Use * for every child, ~1 for /, ~0 for ~, and ~2 for a literal *.</small></label>
          <label>Replacement JSON value<input value={replacement} spellCheck={false}
            onChange={event => { setReplacement(event.target.value); clearResult(); }}/>
            <small>For example, "REDACTED", null, or 0.</small></label>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {result && <>
          <p role="status">{result.masks} {result.masks === 1 ? "value masked" : "values masked"}. Review the output before sharing.</p>
          {unmatched.length > 0 && <p role="alert">No match for {unmatched.map(({ path }) => path).join(", ")}.</p>}
          {result.masks > 0 && <label>Masked JSON<textarea readOnly rows={7} value={result.output}/></label>}
        </>}
        {notice && <p role="status">{notice}</p>}
      </main>
      <footer>
        <button type="button" onClick={onClose}>Close</button>
        {result && result.masks > 0 && <>
          <button type="button" onClick={() => void copyMaskedJson(result.output)}><Copy aria-hidden="true"/> Copy masked JSON</button>
          <button type="button" onClick={() => onDownload(new Blob([result.output], { type: "application/json" }), "masked-payload.json")}>
            <Download aria-hidden="true"/> Download</button>
        </>}
        <button type="submit" className="primary" disabled={loading || !source.trim() || !selectors.trim()}>{loading ? "Reading file…" : "Preview masking"}</button>
      </footer>
    </form>
  </section></ModalLayer>;
}
