import { useState } from "react";
import { Copy, Plus, Trash2 } from "lucide-react";
import { ToolDialog } from "./DailyTools";
import { newStudioId } from "./studioObjectName";
import {
  buildQueryString, calculateChecksum, checksumAlgorithms, checksumByteLimit, expectedChecksum,
  generateUuidBatch, queryRowLimit, uuidBatchLimit, type ChecksumAlgorithm,
} from "./integrationUtilityHelpers";

type ToolProps = { onClose: () => void };

export function CopyableResult({ label, value, rows }: { label: string; value: string; rows: number }) {
  const [status, setStatus] = useState("");
  return <div className="developer-tool-result">
    <label>{label}<textarea readOnly rows={rows} value={value} spellCheck={false}
      onFocus={event => event.currentTarget.select()}/></label>
    <button type="button" onClick={async () => {
      try {
        await navigator.clipboard.writeText(value);
        setStatus("Copied.");
      } catch {
        setStatus("Clipboard unavailable. Select the result and copy it manually.");
      }
    }}><Copy aria-hidden="true"/> Copy</button>
    {status && <small role="status">{status}</small>}
  </div>;
}

const newParameter = () => ({ id: newStudioId(), name: "", value: "" });

export function QueryStringBuilder({ onClose, initial }: ToolProps & { initial?: { name: string; value: string }[] }) {
  const [rows, setRows] = useState(() => initial?.map(parameter => ({ ...parameter, id: newStudioId() })) ?? [newParameter()]);
  const [percentSpaces, setPercentSpaces] = useState(true);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");

  function clearResult() { setQuery(""); setError(""); }

  function changeParameter(id: string, field: "name" | "value", value: string) {
    setRows(previous => previous.map(row => row.id === id ? { ...row, [field]: value } : row));
    clearResult();
  }

  function build() {
    clearResult();
    try { setQuery(buildQueryString(rows, percentSpaces)); }
    catch (reason) { setError((reason as Error).message); }
  }

  return <ToolDialog title="Query String Builder" action="Build query string" run={build} onClose={onClose}
    disabled={!rows.some(row => row.name || row.value)}>
    <div className="developer-query-rows">
      {rows.map((row, index) => <div className="developer-query-row" key={row.id}>
        <label><span>Parameter {index + 1} name</span><input autoFocus={index === 0} spellCheck={false} maxLength={4096}
          value={row.name} onChange={event => changeParameter(row.id, "name", event.target.value)}/></label>
        <label><span>Value</span><input aria-label={`Parameter ${index + 1} value`} spellCheck={false} maxLength={4096}
          value={row.value} onChange={event => changeParameter(row.id, "value", event.target.value)}/></label>
        <button type="button" aria-label={`Remove parameter ${index + 1}`} disabled={rows.length === 1}
          onClick={() => { setRows(previous => previous.filter(item => item.id !== row.id)); clearResult(); }}>
          <Trash2 aria-hidden="true"/>
        </button>
      </div>)}
    </div>
    <div className="developer-tool-actions">
      <button type="button" disabled={rows.length >= queryRowLimit}
        onClick={() => { setRows(previous => [...previous, newParameter()]); clearResult(); }}>
        <Plus aria-hidden="true"/> Add parameter
      </button>
      <label><span><input type="checkbox" checked={percentSpaces}
        onChange={event => { setPercentSpaces(event.target.checked); clearResult(); }}/> Encode spaces as %20</span></label>
    </div>
    {error && <p role="alert">{error}</p>}
    {query && <CopyableResult label="Query string" value={query} rows={3}/>}
  </ToolDialog>;
}

export function ChecksumTool({ onClose, initial }: ToolProps & { initial?: { input: string; digest: string } }) {
  const [mode, setMode] = useState<"text" | "file">("text");
  const [algorithm, setAlgorithm] = useState<ChecksumAlgorithm>("SHA-256");
  const [text, setText] = useState(initial?.input ?? "");
  const [file, setFile] = useState<File>();
  const [expected, setExpected] = useState(initial?.digest ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ hex: string; byteCount: number; matches?: boolean }>();

  function clearResult() { setResult(undefined); setError(""); }

  async function calculate() {
    const source = mode === "text" ? text : file;
    if (source === undefined || busy) return;
    clearResult();
    setBusy(true);
    try {
      const check = expectedChecksum(expected, algorithm);
      const checksum = await calculateChecksum(source, algorithm);
      setResult({ ...checksum, matches: check === undefined ? undefined : check === checksum.hex });
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }

  return <ToolDialog title="Checksum" action={busy ? "Calculating…" : "Calculate checksum"} run={() => void calculate()}
    onClose={onClose} disabled={busy || (mode === "file" && !file)}>
    <fieldset className="developer-checksum-fields" disabled={busy}>
      <label>Source<select value={mode} onChange={event => {
        setMode(event.target.value === "file" ? "file" : "text"); setFile(undefined); clearResult();
      }}><option value="text">Pasted text (UTF-8)</option><option value="file">File (original bytes)</option></select></label>
      <label>Algorithm<select value={algorithm}
        onChange={event => { setAlgorithm(event.target.value as ChecksumAlgorithm); clearResult(); }}>
        {checksumAlgorithms.map(name => <option key={name}>{name}</option>)}
      </select></label>
      {mode === "text" ? <label className="developer-tool-wide">Payload<textarea autoFocus rows={5} spellCheck={false} maxLength={checksumByteLimit} value={text}
        onChange={event => { setText(event.target.value); clearResult(); }}/></label>
        : <label className="developer-tool-wide">Choose file<input type="file"
          onChange={event => { setFile(event.target.files?.[0]); clearResult(); }}/></label>}
      <label className="developer-tool-wide">Expected checksum<input value={expected} spellCheck={false} maxLength={256}
        placeholder="Optional hexadecimal checksum"
        onChange={event => { setExpected(event.target.value); clearResult(); }}/></label>
    </fieldset>
    <small>Up to 16 MiB. Spaces and line endings affect the checksum.</small>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p role="status">{result.byteCount.toLocaleString()} bytes{result.matches === undefined ? ""
        : result.matches ? " · Checksum matches" : " · Checksum does not match"}</p>
      <CopyableResult label={`${algorithm} checksum`} value={result.hex} rows={3}/>
    </>}
  </ToolDialog>;
}

export function UuidGenerator({ onClose, initialCount }: ToolProps & { initialCount?: string }) {
  const [count, setCount] = useState(initialCount ?? "1");
  const [output, setOutput] = useState("");
  const [error, setError] = useState("");
  return <ToolDialog title="UUID Generator" action="Generate UUIDs" onClose={onClose} disabled={!count} run={() => {
    setError("");
    try { setOutput(generateUuidBatch(Number(count)).join("\n")); }
    catch (reason) { setOutput(""); setError((reason as Error).message); }
  }}>
    <label>Number of UUIDs<input type="number" autoFocus min={1} max={uuidBatchLimit} step={1} value={count}
      onChange={event => { setCount(event.target.value); setOutput(""); setError(""); }}/></label>
    <small>Random version 4 UUIDs, one per line.</small>
    {error && <p role="alert">{error}</p>}
    {output && <CopyableResult key={output} label="Generated UUIDs" value={output} rows={Math.min(10, Math.max(3, Number(count)))}/>}
  </ToolDialog>;
}
