import { useId, useMemo, useState } from "react";
import { Ruler, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { calculatePayloadBudget, utf8PayloadBytes } from "./payloadBudgetMath";
import "./developer-tools.css";

const formatBytes = (value: number) => value.toLocaleString();

export default function PayloadBudget({ onClose, initial }: { initial?: { input: string; overhead: string; limit: string }; onClose: () => void }) {
  const title = useId();
  const [mode, setMode] = useState<"text" | "file">("text");
  const [text, setText] = useState(initial?.input ?? "");
  const [file, setFile] = useState<{ name: string; size: number }>();
  const [overhead, setOverhead] = useState(initial?.overhead ?? "0");
  const [limit, setLimit] = useState(initial?.limit ?? "");
  const rawBytes = useMemo(() => mode === "text" ? utf8PayloadBytes(text) : file?.size, [file, mode, text]);
  const { rows, error } = useMemo(() => {
    if (rawBytes === undefined) return {};
    try {
      return { rows: calculatePayloadBudget(rawBytes, Number(overhead || 0), limit === "" ? undefined : Number(limit)) };
    } catch (reason) {
      return { error: reason instanceof Error ? reason.message : "Calculate with valid byte counts." };
    }
  }, [rawBytes, overhead, limit]);

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Ruler aria-hidden="true"/><h2 id={title}>Payload Budget</h2>
      <button type="button" aria-label="Close Payload Budget" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <main>
      <fieldset>
        <label>Payload source<select value={mode} onChange={event => setMode(event.target.value === "file" ? "file" : "text")}>
          <option value="text">Pasted text (UTF-8)</option><option value="file">File (original bytes)</option>
        </select></label>
        {mode === "text" ? <label className="developer-tool-wide">Payload<textarea rows={5} value={text}
          placeholder="Type or paste the payload" spellCheck={false}
          onChange={event => setText(event.target.value)}/></label> : <label className="developer-tool-wide">Choose file<input type="file"
            onChange={event => {
              const selected = event.currentTarget.files?.[0];
              setFile(selected ? { name: selected.name, size: selected.size } : undefined);
            }}/>{file && <small>{file.name}</small>}</label>}
        <label>Envelope and headers (bytes)<input type="number" min="0" step="1" value={overhead}
          onChange={event => setOverhead(event.target.value)}/></label>
        <label>Message limit (bytes)<input type="number" min="0" step="1" value={limit} placeholder="Optional"
          onChange={event => setLimit(event.target.value)}/></label>
      </fieldset>
      <small>Use the limit and overhead for your destination. Base64 counts include padding.</small>
      {error && <p role="alert">{error}</p>}
      {rows && <table aria-label="Payload size in bytes">
        <thead><tr><th scope="col">Encoding</th><th scope="col">Payload bytes</th><th scope="col">Total bytes</th>
          {limit !== "" && <><th scope="col">Budget</th><th scope="col">Max raw bytes</th></>}</tr></thead>
        <tbody>{rows.map(({ label, bytes, total, remaining, maxPayload }) => <tr key={label}>
          <th scope="row">{label}</th><td>{formatBytes(bytes)}</td><td>{formatBytes(total)}</td>
          {remaining !== undefined && <td>{remaining < 0 ? `${formatBytes(-remaining)} over` : `${formatBytes(remaining)} left`}</td>}
          {remaining !== undefined && <td>{maxPayload === undefined ? "No room" : formatBytes(maxPayload)}</td>}
        </tr>)}</tbody>
      </table>}
    </main>
    <footer><button type="button" onClick={onClose}>Close</button></footer>
  </section></ModalLayer>;
}
