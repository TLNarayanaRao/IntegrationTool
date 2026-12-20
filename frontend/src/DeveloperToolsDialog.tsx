import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Copy, Wrench, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import {
  convertDocument, convertInstant, decodeJwt, decodeText, diffJson, encodeText, explainCron, formatJson, hashText,
  inferJsonSchema, parseDocument, parseJson, testRegex,
  type Codec, type DocumentFormat, type HashAlgorithm, type JsonDifference, type KeyEncoding, type RegexMatch,
} from "./developerTools";
import { toolkitSamples } from "./developerToolSamples";
import "./developer-tools.css";
import "./developer-toolkit.css";

// Every tool runs in the browser. The cron tab asks the local Studio runtime
// for upcoming times so the preview uses the scheduler's own rules.
const tabs = [
  { id: "jwt", label: "JWT", action: "Decode token" },
  { id: "encode", label: "Encode / decode", action: "Convert" },
  { id: "hash", label: "Hash / HMAC", action: "Calculate" },
  { id: "time", label: "Timestamps", action: "Convert time" },
  { id: "cron", label: "Cron", action: "Explain schedule" },
  { id: "convert", label: "JSON / XML / YAML", action: "Convert document" },
  { id: "schema", label: "JSON Schema", action: "Generate schema" },
  { id: "regex", label: "Regex", action: "Test pattern" },
  { id: "diff", label: "Payload diff", action: "Compare" },
] as const;
type Tab = typeof tabs[number]["id"];

type Result =
  | { kind: "text"; text: string; notes?: string[] }
  | { kind: "jwt"; value: ReturnType<typeof decodeJwt> }
  | { kind: "time"; value: ReturnType<typeof convertInstant> }
  | { kind: "cron"; value: ReturnType<typeof explainCron>; occurrences?: string[]; previewError?: string }
  | { kind: "regex"; matches: RegexMatch[]; truncated: boolean }
  | { kind: "diff"; differences: JsonDifference[]; truncated: boolean };

const sampleJwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJvcmRlci1zZXJ2aWNlIiwiaWF0IjoxNzk2ODMyOTAwLCJleHAiOjE3OTY4MzY1MDB9.c2lnbmF0dXJl";

function Field({ label, children, wide }: { label: string; children: ReactNode; wide?: boolean }) {
  return <label className={wide ? "developer-tool-wide" : undefined}>{label}{children}</label>;
}

export default function DeveloperToolsDialog({ onClose, initialInput }: { onClose: () => void; initialInput?: string }) {
  const title = useId();
  const [tab, setTab] = useState<Tab>("jwt");
  const [values, setValues] = useState<Record<string, string>>({
    jwt: initialInput ?? "", encodeInput: "", codec: "base64", direction: "encode",
    hashInput: "", algorithm: "SHA-256", hmacKey: "", keyEncoding: "text",
    time: "", unit: "auto", zones: `UTC\n${Intl.DateTimeFormat().resolvedOptions().timeZone || "Europe/London"}\nAmerica/New_York\nAsia/Kolkata`,
    cron: "0 9 * * 1-5", cronCount: "5",
    document: "", from: "json", to: "yaml", rootName: "root",
    schemaInput: "", regex: "(?<key>\\w+)=(\\d+)", flags: "g", regexInput: "a=1, b=22",
    left: "", right: "", diffFormat: "json",
  });
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const value = (key: string) => values[key] ?? "";
  const set = (key: string) => (event: { target: { value: string } }) => {
    setValues(current => ({ ...current, [key]: event.target.value }));
    setResult(undefined); setError(""); setCopied(false);
  };
  const choose = (next: Tab) => { request.current?.abort(); setTab(next); setResult(undefined); setError(""); setCopied(false); setBusy(false); };
  const active = tabs.find(item => item.id === tab)!;
  const samples = toolkitSamples[tab];
  const sampleIndex = samples.findIndex(sample => Object.entries(sample.values).every(([key, text]) => value(key) === text));
  const loadSample = (index: number) => {
    const sample = samples[index];
    if (!sample) return;
    request.current?.abort();
    setValues(current => ({ ...current, ...sample.values }));
    setResult(undefined); setError(""); setCopied(false); setBusy(false);
  };
  const diffFormat = value("diffFormat") as DocumentFormat;
  const diffLabel = diffFormat === "xml" ? "XML" : diffFormat === "yaml" ? "YAML" : "JSON";

  async function run() {
    setError(""); setResult(undefined); setCopied(false);
    try {
      switch (tab) {
        case "jwt": setResult({ kind: "jwt", value: decodeJwt(value("jwt")) }); break;
        case "encode": {
          const codec = value("codec") as Codec;
          setResult({ kind: "text", text: value("direction") === "encode" ? encodeText(value("encodeInput"), codec) : decodeText(value("encodeInput"), codec) });
          break;
        }
        case "hash": {
          setBusy(true);
          const key = value("hmacKey") ? { value: value("hmacKey"), encoding: value("keyEncoding") as KeyEncoding } : undefined;
          const digest = await hashText(value("hashInput"), value("algorithm") as HashAlgorithm, key);
          setResult({ kind: "text", text: `Hex:    ${digest.hex}\nBase64: ${digest.base64}`,
            notes: [`${key ? "HMAC-" : ""}${value("algorithm")} over ${digest.bytes} UTF-8 bytes.`] });
          break;
        }
        case "time": setResult({ kind: "time", value: convertInstant(value("time"), value("zones").split(/[\n,]+/), value("unit") as "auto") }); break;
        case "cron": {
          const explained = explainCron(value("cron"));
          setResult({ kind: "cron", value: explained });
          const count = Math.min(25, Math.max(1, Math.trunc(Number(value("cronCount")) || 5)));
          request.current?.abort();
          const controller = new AbortController();
          request.current = controller;
          setBusy(true);
          try {
            const response = await fetch("/api/schedule-preview", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ expression: value("cron"), count }), signal: controller.signal });
            const body = await response.json().catch(() => null);
            if (controller.signal.aborted) return;
            setResult(response.ok && body ? { kind: "cron", value: explained, occurrences: body.occurrences }
              : { kind: "cron", value: explained, previewError: body?.detail ? String(body.detail) : `The runtime could not preview this schedule (HTTP ${response.status}).` });
          } catch (reason) {
            if ((reason as Error).name === "AbortError") return;
            setResult({ kind: "cron", value: explained, previewError: "Start the local Studio runtime to list the next run times." });
          }
          break;
        }
        case "convert":
          setResult({ kind: "text", text: convertDocument(value("document"), value("from") as DocumentFormat, value("to") as DocumentFormat, { rootName: value("rootName") }),
            notes: value("from") === "xml" || value("to") === "xml" ? ["XML attributes use @name keys, element text with attributes uses #text, and repeated elements become arrays. XML values are text."] : [] });
          break;
        case "schema":
          setResult({ kind: "text", text: JSON.stringify(inferJsonSchema(parseJson(value("schemaInput"))), null, 2),
            notes: ["Review required properties and formats: one sample cannot show every optional field."] });
          break;
        case "regex": {
          const found = testRegex(value("regex"), value("flags"), value("regexInput"));
          setResult({ kind: "regex", matches: found.matches, truncated: found.truncated });
          break;
        }
        case "diff": {
          const compared = diffJson(parseDocument(value("left"), diffFormat), parseDocument(value("right"), diffFormat));
          setResult({ kind: "diff", ...compared });
          break;
        }
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "This input could not be processed.");
    } finally {
      setBusy(false);
    }
  }

  const copyText = result?.kind === "text" ? result.text
    : result?.kind === "jwt" ? `${formatJson(result.value.header)}\n${formatJson(result.value.claims)}`
      : result?.kind === "time" ? result.value.zones.map(row => `${row.zone}\t${row.local || row.error}`).join("\n")
        : result?.kind === "diff" ? result.differences.map(item => `${item.kind}\t${item.path || "/"}\t${item.before ?? ""}\t${item.after ?? ""}`).join("\n")
          : "";
  const disabled = busy || (tab === "jwt" && !value("jwt").trim()) || (tab === "time" && !value("time").trim()) ||
    (tab === "convert" && !value("document").trim()) || (tab === "schema" && !value("schemaInput").trim()) ||
    (tab === "diff" && (!value("left").trim() || !value("right").trim())) || (tab === "cron" && !value("cron").trim());

  return <ModalLayer><section className="developer-tool-dialog developer-toolkit" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Wrench aria-hidden="true"/><h2 id={title}>Developer Toolkit</h2>
      <button type="button" aria-label="Close Developer Toolkit" onClick={onClose}><X aria-hidden="true"/></button></header>
    <nav className="developer-toolkit-tabs" role="tablist" aria-label="Developer tools">
      {tabs.map(item => <button key={item.id} type="button" role="tab" aria-selected={tab === item.id} className={tab === item.id ? "active" : ""}
        onClick={() => choose(item.id)}>{item.label}</button>)}
    </nav>
    <form onSubmit={event => { event.preventDefault(); if (!disabled) void run(); }}>
      <main role="tabpanel" aria-label={active.label}>
        <fieldset>
          <Field label="Example" wide><select value={sampleIndex < 0 ? "" : String(sampleIndex)} onChange={event => loadSample(Number(event.target.value))}>
            <option value="" disabled>Custom input</option>
            {samples.map((sample, index) => <option key={sample.label} value={index}>{sample.label}</option>)}
          </select></Field>
          {sampleIndex >= 0 && <small><b>Expected result</b> {samples[sampleIndex].expected}</small>}
          {tab === "jwt" && <>
            <Field label="JSON Web Token" wide><textarea autoFocus rows={5} spellCheck={false} value={value("jwt")} onChange={set("jwt")} placeholder={sampleJwt}/></Field>
            <small>Decoded locally. The token is never sent anywhere and its signature is not verified.</small>
          </>}
          {tab === "encode" && <>
            <Field label="Input" wide><textarea autoFocus rows={5} spellCheck={false} value={value("encodeInput")} onChange={set("encodeInput")}/></Field>
            <Field label="Encoding"><select value={value("codec")} onChange={set("codec")}>
              <option value="base64">Base64</option><option value="base64url">Base64URL</option><option value="hex">Hex (UTF-8 bytes)</option>
              <option value="url">URL component (%20)</option><option value="url-form">URL form (+ for spaces)</option><option value="html">HTML entities</option>
              <option value="quoted-printable">Quoted-printable (email)</option>
            </select></Field>
            <Field label="Direction"><select value={value("direction")} onChange={set("direction")}>
              <option value="encode">Encode text</option><option value="decode">Decode to text</option></select></Field>
          </>}
          {tab === "hash" && <>
            <Field label="Message (UTF-8)" wide><textarea autoFocus rows={4} spellCheck={false} value={value("hashInput")} onChange={set("hashInput")}/></Field>
            <Field label="Algorithm"><select value={value("algorithm")} onChange={set("algorithm")}>
              {["SHA-1", "SHA-256", "SHA-384", "SHA-512"].map(name => <option key={name}>{name}</option>)}</select></Field>
            <Field label="HMAC key (leave empty for a plain hash)"><input type="password" autoComplete="off" spellCheck={false} value={value("hmacKey")} onChange={set("hmacKey")}/></Field>
            <Field label="Key encoding"><select value={value("keyEncoding")} onChange={set("keyEncoding")}>
              <option value="text">UTF-8 text</option><option value="hex">Hex</option><option value="base64">Base64</option></select></Field>
            <small>Calculated with the browser's Web Crypto API. Use test keys only; SHA-1 is shown for legacy interoperability.</small>
          </>}
          {tab === "time" && <>
            <Field label="Epoch seconds, epoch milliseconds or ISO 8601 time"><input autoFocus spellCheck={false} value={value("time")} onChange={set("time")} placeholder="2026-12-09T09:15:00.250-07:00"/></Field>
            <Field label="Epoch unit"><select value={value("unit")} onChange={set("unit")}>
              <option value="auto">Detect (up to 11 digits = seconds, 14 = yyyyMMddHHmmss)</option><option value="seconds">Seconds</option><option value="milliseconds">Milliseconds</option></select></Field>
            <Field label="Time zones (one per line)" wide><textarea rows={4} spellCheck={false} value={value("zones")} onChange={set("zones")}/></Field>
            <small>An ISO time without an offset is read as UTC. Compact SAP-style yyyyMMddHHmmss and ISO basic times such as 20261209T143000+0100 are accepted.</small>
          </>}
          {tab === "cron" && <>
            <Field label="Cron expression (minute hour day-of-month month day-of-week, UTC)"><input autoFocus spellCheck={false} value={value("cron")} onChange={set("cron")}/></Field>
            <Field label="Upcoming runs to list (1–25)"><input type="number" min={1} max={25} value={value("cronCount")} onChange={set("cronCount")}/></Field>
            <small>Next run times come from the local Studio runtime, so they match the Scheduler activity.</small>
          </>}
          {tab === "convert" && <>
            <Field label="Document" wide><textarea autoFocus rows={8} spellCheck={false} value={value("document")} onChange={set("document")}/></Field>
            <Field label="From"><select value={value("from")} onChange={set("from")}><option value="json">JSON</option><option value="xml">XML</option><option value="yaml">YAML</option></select></Field>
            <Field label="To"><select value={value("to")} onChange={set("to")}><option value="json">JSON (pretty-printed)</option><option value="xml">XML</option><option value="yaml">YAML</option></select></Field>
            {value("to") === "xml" && <Field label="Root element for arrays and multi-key objects"><input spellCheck={false} value={value("rootName")} onChange={set("rootName")}/></Field>}
          </>}
          {tab === "schema" && <>
            <Field label="Sample JSON payload" wide><textarea autoFocus rows={8} spellCheck={false} value={value("schemaInput")} onChange={set("schemaInput")}/></Field>
            <small>Generates JSON Schema draft 2020-12. Arrays merge the shapes of their items.</small>
          </>}
          {tab === "regex" && <>
            <Field label="Pattern (JavaScript syntax)"><input autoFocus spellCheck={false} value={value("regex")} onChange={set("regex")}/></Field>
            <Field label="Flags"><input spellCheck={false} value={value("flags")} onChange={set("flags")} placeholder="gimsuy"/></Field>
            <Field label="Test text" wide><textarea rows={5} spellCheck={false} value={value("regexInput")} onChange={set("regexInput")}/></Field>
            <small>Patterns run in this browser. Python's re module used by Script and mapping functions differs in some syntax.</small>
          </>}
          {tab === "diff" && <>
            <Field label="Format" wide><select value={diffFormat} onChange={set("diffFormat")}><option value="json">JSON</option><option value="xml">XML</option><option value="yaml">YAML</option></select></Field>
            <Field label={`Before (${diffLabel})`}><textarea autoFocus rows={8} spellCheck={false} value={value("left")} onChange={set("left")}/></Field>
            <Field label={`After (${diffLabel})`}><textarea rows={8} spellCheck={false} value={value("right")} onChange={set("right")}/></Field>
            <small>Arrays are compared by position. JSON and YAML numbers are compared exactly, so 1 and 1.0 are equal. XML is compared after the JSON / XML / YAML conversion, where values are text.</small>
          </>}
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {result && <div className="developer-tool-result" aria-live="polite">{renderResult(result)}</div>}
      </main>
      <footer>
        {copyText && <button type="button" onClick={() => { void navigator.clipboard?.writeText(copyText).then(() => setCopied(true), () => setCopied(false)); }}>
          <Copy aria-hidden="true"/>{copied ? "Copied" : "Copy result"}</button>}
        <button type="button" onClick={onClose}>Close</button>
        <button type="submit" className="primary" disabled={disabled}>{busy ? "Working…" : active.action}</button>
      </footer>
    </form>
  </section></ModalLayer>;
}

function renderResult(result: Result): ReactNode {
  switch (result.kind) {
    case "text":
      return <>{result.notes?.map(note => <small key={note}>{note}</small>)}<pre className="developer-toolkit-output">{result.text}</pre></>;
    case "jwt": {
      const { header, claims, times, warnings, note, algorithm } = result.value;
      return <>
        <p role="status">{note} Algorithm: {algorithm || "not set"}.</p>
        {warnings.map(warning => <p key={warning} role="alert">{warning}</p>)}
        {!!times.length && <table aria-label="Token times"><thead><tr><th scope="col">Claim</th><th scope="col">UTC</th><th scope="col">Relative</th></tr></thead>
          <tbody>{times.map(time => <tr key={time.claim}><th scope="row">{time.label} ({time.claim})</th><td>{time.iso}</td><td>{time.relative}</td></tr>)}</tbody></table>}
        <h3>Header</h3><pre className="developer-toolkit-output">{formatJson(header)}</pre>
        <h3>Claims</h3><pre className="developer-toolkit-output">{formatJson(claims)}</pre>
      </>;
    }
    case "time":
      return <>
        <table aria-label="Instant"><tbody>
          <tr><th scope="row">UTC (ISO 8601)</th><td>{result.value.iso}</td></tr>
          <tr><th scope="row">Epoch seconds</th><td>{result.value.epochSeconds}</td></tr>
          <tr><th scope="row">Epoch milliseconds</th><td>{result.value.epochMilliseconds}</td></tr>
        </tbody></table>
        <table aria-label="Time zones"><thead><tr><th scope="col">Time zone</th><th scope="col">Local time</th><th scope="col">Offset</th></tr></thead>
          <tbody>{result.value.zones.map(row => <tr key={row.zone}><th scope="row">{row.zone}</th><td>{row.local || row.error}</td><td>{row.offset}</td></tr>)}</tbody></table>
      </>;
    case "cron":
      return <>
        <p role="status">{result.value.summary}</p>
        <table aria-label="Cron fields"><thead><tr><th scope="col">Field</th><th scope="col">Value</th><th scope="col">Meaning</th></tr></thead>
          <tbody>{result.value.fields.map(field => <tr key={field.name}><th scope="row">{field.name}</th><td><code>{field.value}</code></td><td>{field.meaning}</td></tr>)}</tbody></table>
        {result.previewError && <p role="alert">{result.previewError}</p>}
        {result.occurrences && (result.occurrences.length
          ? <><h3>Next runs (UTC)</h3><ol>{result.occurrences.map(time => <li key={time}>{time}</li>)}</ol></>
          : <p>No run time occurs within the scheduler's one-year search window.</p>)}
        {!result.occurrences && !result.previewError && <small>Loading upcoming runs…</small>}
      </>;
    case "regex":
      return result.matches.length ? <>
        <p role="status">{result.matches.length}{result.truncated ? "+" : ""} match{result.matches.length === 1 ? "" : "es"}</p>
        <div className="developer-toolkit-scroll"><table aria-label="Regex matches"><thead><tr><th scope="col">#</th><th scope="col">Range</th><th scope="col">Match</th><th scope="col">Groups</th></tr></thead>
          <tbody>{result.matches.map((match, index) => <tr key={index}><th scope="row">{index + 1}</th><td>{match.index}–{match.end}</td><td><code>{match.text}</code></td>
            <td>{match.groups.map(group => <div key={group.name}><b>{group.name}</b>: {group.value === null ? <i>not matched</i> : <code>{group.value}</code>}</div>)}</td></tr>)}</tbody></table></div>
      </> : <p role="status">No matches.</p>;
    case "diff":
      return result.differences.length ? <>
        <p role="status">{result.differences.length}{result.truncated ? "+" : ""} difference{result.differences.length === 1 ? "" : "s"}</p>
        <div className="developer-toolkit-scroll"><table aria-label="Payload differences"><thead><tr><th scope="col">Change</th><th scope="col">JSON Pointer</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
          <tbody>{result.differences.map((item, index) => <tr key={index} className={`developer-diff-${item.kind}`}><th scope="row">{item.kind === "type" ? "type changed" : item.kind}</th>
            <td><code>{item.path || "/"}</code></td><td><code>{item.before ?? ""}</code></td><td><code>{item.after ?? ""}</code></td></tr>)}</tbody></table></div>
      </> : <p role="status">The documents are structurally identical.</p>;
  }
}
