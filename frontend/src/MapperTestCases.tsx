import { useEffect, useRef, useState } from "react";
import ModalLayer from "./ModalLayer";
import { newStudioId } from "./studioObjectName";

type OutputFormat = "json" | "xml" | "text";
type MappingResult = { valid?: boolean; validationErrors?: string[]; output?: unknown; outputText?: string; outputFormat?: OutputFormat };
type TestCase = { id: string; name: string; input: string; expected: string };
type Outcome = { id: string; passed: boolean; detail: string; actual?: string };
const maxCases = 20;
const maxSampleLength = 64 * 1024;
const blankCase = (input: string, expected: string) => ({ id:"", name:"", input, expected });

export function mappingOutput(result: MappingResult): string {
  return result.outputText ?? (typeof result.output === "string" ? result.output : JSON.stringify(result.output === undefined ? {} : result.output, null, 2));
}

function exactJsonNumber(token: string): string {
  const [mantissa, exponent = "0"] = token.toLowerCase().split("e");
  const [whole, fraction = ""] = mantissa.replace(/^-/, "").split(".");
  const digits = (whole + fraction).replace(/^0+/, "");
  const coefficient = digits.replace(/0+$/, "");
  if (!coefficient) return "0";
  const scale = BigInt(exponent) + BigInt(digits.length - coefficient.length - fraction.length);
  return `${mantissa.startsWith("-") ? "-" : ""}${coefficient}e${scale}`;
}

function parseExactJson(text: string): unknown {
  // Check the original syntax before rewriting numeric tokens as strings.
  JSON.parse(text);
  const atoms = /"(?:\\[\s\S]|[^"\\])*"|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[Ee][+-]?\d+)?/g;
  // Every original string, including keys, gets a separate prefix so it
  // cannot compare equal to a number's exact decimal representation.
  return JSON.parse(text.replace(atoms, token => JSON.stringify(token.startsWith('"')
    ? `s${JSON.parse(token)}` : `n${exactJsonNumber(token)}`)));
}

export function compareMappingOutput(expected: string, actual: string, format: OutputFormat): string | undefined {
  const different = "Output differs from the expected result.";
  if (format !== "json") return expected.trim() === actual.trim() ? undefined : different;
  const normalize = (value: unknown): unknown => {
    if (Array.isArray(value)) return value.map(normalize);
    if (value && typeof value === "object")
      return Object.fromEntries(Object.entries(value).sort(([left],[right]) => left < right ? -1 : left > right ? 1 : 0)
        .map(([name,child]) => [name,normalize(child)]));
    return value;
  };
  let reference: unknown;
  try { reference = parseExactJson(expected); }
  catch { return "Expected output must be valid JSON."; }
  try {
    return JSON.stringify(normalize(reference)) === JSON.stringify(normalize(parseExactJson(actual))) ? undefined : different;
  } catch { return "The JSON output could not be compared."; }
}

function savedCases(key: string): TestCase[] {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(key) || "[]");
    if (Array.isArray(data)) return data.filter(item => item && typeof item.id === "string" &&
      typeof item.name === "string" && typeof item.input === "string" && typeof item.expected === "string").slice(0,maxCases);
  } catch { /* Use an empty test list. */ }
  return [];
}

export default function MapperTestCases({ scope, sample, expected, execute, onClose }: {
  scope: string; sample: string; expected: string;
  execute: (input: string, signal: AbortSignal) => Promise<MappingResult>; onClose: () => void;
}) {
  const key = `mina-mapping-tests:${scope}`;
  const [cases, setCases] = useState(() => savedCases(key));
  const [draft, setDraft] = useState(() => blankCase(sample,expected));
  const [results, setResults] = useState<Outcome[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const save = (next: TestCase[]) => {
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setCases(next); setResults([]); setError("");
      return true;
    } catch { setError("Could not save cases in local Studio storage."); return false; }
  };
  const saveDraft = (event: React.FormEvent) => {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name || !draft.input.trim()) { setError("Enter a name and sample input."); return; }
    if (cases.some(item => item.id !== draft.id && item.name.toLowerCase() === name.toLowerCase())) {
      setError("A test case already uses this name."); return;
    }
    if (!draft.id && cases.length >= maxCases) { setError(`This activity can store up to ${maxCases} cases.`); return; }
    if (draft.input.length > maxSampleLength || draft.expected.length > maxSampleLength) {
      setError("Choose a smaller sample and expected output. Each field can hold up to 65,536 characters."); return;
    }
    const item = { ...draft, id: draft.id || newStudioId(), name };
    if (save(draft.id ? cases.map(stored => stored.id === item.id ? item : stored) : [...cases,item])) setDraft(item);
  };
  const run = async (selected: TestCase[]) => {
    if (!selected.length || busy) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setResults([]); setError("");
    try {
      for (const item of selected) {
        let result: Outcome;
        try {
          const output = await execute(item.input,controller.signal);
          const actual = mappingOutput(output);
          const format = output.outputFormat ?? (typeof output.output === "string" ? "text" : "json");
          const difference = output.valid === false ? (output.validationErrors || []).join(" · ") || "Output validation failed." : compareMappingOutput(item.expected,actual,format);
          result = { id:item.id, passed:!difference, detail:difference || "Output matched", actual };
        } catch (failure) {
          result = { id:item.id, passed:false, detail:failure instanceof Error ? failure.message : "Mapping test failed." };
        }
        if (controller.signal.aborted) break;
        setResults(values => [...values,result]);
      }
    } finally { if (request.current === controller) { request.current = null; setBusy(false); } }
  };
  return <ModalLayer onEscape={onClose}><div className="runtime-modal workspace-modal mapping-test-cases" role="dialog" aria-modal="true" aria-label="Mapping test cases">
    <header><b>Mapping test cases</b><button type="button" onClick={onClose} aria-label="Close mapping test cases">×</button></header>
    <main>
      <p>Use synthetic samples. Cases are saved locally for this activity.</p>
      <div className="mapping-case-chooser">
        <label>Saved case<select disabled={busy} value={draft.id} onChange={event => setDraft(cases.find(item => item.id === event.target.value) || blankCase(sample,expected))}>
          <option value="">New test case</option>{cases.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <button type="button" disabled={busy || !draft.id} onClick={() => {if (save(cases.filter(item => item.id !== draft.id))) setDraft(blankCase(sample,expected));}}>Delete case</button>
      </div>
      <form onSubmit={saveDraft}>
        <label>Case name<input value={draft.name} disabled={busy} maxLength={80} onChange={event => setDraft({...draft,name:event.target.value})}/></label>
        <div className="mapping-case-payloads"><label>Sample input<textarea value={draft.input} disabled={busy} spellCheck={false} maxLength={maxSampleLength} onChange={event => setDraft({...draft,input:event.target.value})}/></label>
          <label>Expected output<textarea value={draft.expected} disabled={busy} spellCheck={false} maxLength={maxSampleLength} onChange={event => setDraft({...draft,expected:event.target.value})}/><small>Leave blank only for empty text output.</small></label></div>
        <button type="submit" disabled={busy}>Save test case</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {(busy || results.length > 0) && <p role="status">{results.filter(item => item.passed).length} passed · {results.filter(item => !item.passed).length} failed{busy ? " · Running…" : ""}</p>}
      {results.map(item => <details key={item.id}><summary>{cases.find(saved => saved.id === item.id)?.name} · {item.detail}</summary>
        <pre>{item.actual ?? item.detail}</pre>
      </details>)}
    </main>
    <footer><button type="button" onClick={onClose}>Close</button>
      <button type="button" disabled={busy || !draft.id} onClick={() => void run(cases.filter(item => item.id === draft.id))}>Run saved case</button>
      {busy ? <button type="button" onClick={() => request.current?.abort()}>Stop tests</button> :
        <button type="button" className="primary" disabled={!cases.length} onClick={() => void run(cases)}>Run all cases</button>}
    </footer>
  </div></ModalLayer>;
}
