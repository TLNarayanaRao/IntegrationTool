import { useId, useState } from "react";
import { Binary, Copy, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { byteFormats, convertBytes, type ByteFormat } from "./integrationToolMath";
import "./developer-tools.css";

const formats = Object.entries(byteFormats);

export default function EncodingLab({ onClose, initialInput }: { initialInput?: string; onClose: () => void }) {
  const title = useId();
  const [from, setFrom] = useState<ByteFormat>("text");
  const [to, setTo] = useState<ByteFormat>("base64");
  const [input, setInput] = useState(initialInput ?? "");
  const [result, setResult] = useState<ReturnType<typeof convertBytes>>();
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");

  function reset() { setResult(undefined); setError(""); setStatus(""); }
  function convert() {
    reset();
    try { setResult(convertBytes(input, from, to)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Conversion failed."); }
  }

  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); setStatus("Copied output."); }
    catch { setStatus("Clipboard unavailable. Select the output to copy it."); }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Binary aria-hidden="true"/><h2 id={title}>Encoding Lab</h2>
      <button type="button" aria-label="Close Encoding Lab" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <form onSubmit={event => { event.preventDefault(); convert(); }}>
      <main>
        <fieldset>
          <label>Source format<select value={from} onChange={event => { setFrom(event.target.value as ByteFormat); reset(); }}>
            {formats.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>Output format<select value={to} onChange={event => { setTo(event.target.value as ByteFormat); reset(); }}>
            {formats.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label className="developer-tool-wide">Input<textarea autoFocus rows={6} value={input} spellCheck={false}
            onChange={event => { setInput(event.target.value); reset(); }}/></label>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {result && <><p role="status">{result.byteCount.toLocaleString()} decoded bytes</p>
          <label>Output<textarea readOnly rows={6} value={result.output} spellCheck={false}/></label></>}
        {status && <p role="status">{status}</p>}
      </main>
      <footer><button type="button" onClick={onClose}>Close</button>
        {result && <button type="button" onClick={() => void copy(result.output)}><Copy aria-hidden="true"/> Copy output</button>}
        <button type="submit" className="primary">Convert</button></footer>
    </form>
  </section></ModalLayer>;
}
