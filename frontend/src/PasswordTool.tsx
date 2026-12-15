import { useEffect, useId, useRef, useState } from "react";
import { Copy, LockKeyhole, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import "./developer-tools.css";

export const PASSWORD_PREFIX = "mina-password:v1:";

export default function PasswordTool({ onClose, initialInput }: { initialInput?: string; onClose: () => void }) {
  const title = useId();
  const [mode, setMode] = useState<"encrypt" | "decrypt">("encrypt");
  const [input, setInput] = useState(initialInput ?? "");
  const [output, setOutput] = useState<string>();
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function clear() {
    setInput("");
    setOutput(undefined);
    setError("");
    setMessage("");
  }

  async function convert() {
    const control = new AbortController();
    request.current = control;
    setBusy(true);
    setError("");
    setMessage("");
    setOutput(undefined);
    try {
      const response = await fetch("/api/studio/passwords", {
        method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
        body: JSON.stringify({ mode, value: input }), signal: control.signal,
      });
      const payload = await response.json();
      if (!response.ok || typeof payload.value !== "string") {
        throw new Error(typeof payload.detail === "string" ? payload.detail : "The local Studio runtime could not process this password.");
      }
      if (!control.signal.aborted) {
        setOutput(payload.value);
        setInput("");
      }
    } catch (reason) {
      if (!control.signal.aborted) setError(reason instanceof Error ? reason.message : "Password tool unavailable.");
    } finally {
      if (!control.signal.aborted) setBusy(false);
    }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><LockKeyhole aria-hidden="true"/><h2 id={title}>Password Encryption</h2>
      <button type="button" aria-label="Close Password Encryption" onClick={onClose}><X aria-hidden="true"/></button></header>
    <form autoComplete="off" onSubmit={event => { event.preventDefault(); if (!busy && input) void convert(); }}>
      <main>
        <fieldset disabled={busy}>
          <label>Operation<select value={mode} onChange={event => { setMode(event.target.value === "decrypt" ? "decrypt" : "encrypt"); clear(); }}>
            <option value="encrypt">Encrypt</option><option value="decrypt">Decrypt</option>
          </select></label>
          <label className="developer-tool-wide">{mode === "encrypt" ? "Password" : "Encrypted value"}
            {mode === "encrypt" ? <input type="password" autoFocus autoComplete="new-password" value={input}
              onChange={event => { setInput(event.target.value); setOutput(undefined); setMessage(""); setError(""); }}/>
              : <textarea rows={4} spellCheck={false} value={input} placeholder={`${PASSWORD_PREFIX}…`}
                onChange={event => { setInput(event.target.value); setOutput(undefined); setMessage(""); setError(""); }}/>}</label>
          <small>The tool uses this Studio runtime’s password key.</small>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {output !== undefined && <label>{mode === "encrypt" ? "Encrypted value" : "Plain password"}
          <textarea readOnly rows={3} spellCheck={false} value={output} onFocus={event => event.currentTarget.select()}/></label>}
        {message && <p role="status">{message}</p>}
      </main>
      <footer>
        <button type="button" onClick={onClose}>Close</button>
        {output !== undefined && <><button type="button" onClick={clear}>Clear</button>
          <button type="button" onClick={async () => {
            try { await navigator.clipboard.writeText(output); setMessage("Copied result."); }
            catch { setMessage("Clipboard unavailable. Select the result to copy it."); }
          }}><Copy aria-hidden="true"/> Copy result</button></>}
        <button type="submit" className="primary" disabled={busy || !input}>{busy ? "Working…" : mode === "encrypt" ? "Encrypt password" : "Decrypt value"}</button>
      </footer>
    </form>
  </section></ModalLayer>;
}
