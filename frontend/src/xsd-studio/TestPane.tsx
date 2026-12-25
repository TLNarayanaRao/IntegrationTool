import { CheckCircle2, Sparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import CodeBox from "./CodeBox";
import type { CheckResult } from "./checkSchema";
import type { SchemaModel } from "./model";
import { exampleDocument } from "./shape";

/** Try the schema: make an example document, or check one of your own. */
export default function TestPane({ model, value, onChange, check }: { model: SchemaModel; value: string; onChange: (value: string) => void; check: (instance: string) => Promise<CheckResult | undefined> }) {
  const elements = model.format === "xsd" ? model.globals().filter(item => item.kind === "element") : [];
  const [root, setRoot] = useState(""), [message, setMessage] = useState<{ text: string; good?: boolean }>(), [result, setResult] = useState<CheckResult>(), [busy, setBusy] = useState(false), [jump, setJump] = useState<{ line: number; at: number }>();
  const turn = useRef(0), start = elements.find(item => item.name === root) || elements[0];
  const [seen, setSeen] = useState(model);
  if (seen !== model) { setSeen(model); setResult(undefined); setMessage(undefined); }
  useEffect(() => () => { turn.current += 1; }, []);
  const validate = async (text = value, hint = "") => {
    const own = ++turn.current;
    setBusy(true); setMessage(undefined); setResult(undefined);
    let found: CheckResult | undefined, failed = "";
    try { found = await check(text); } catch (error) { failed = error instanceof Error ? error.message : String(error); }
    if (own !== turn.current) return;
    setBusy(false);
    if (failed || !found) setMessage({ text: failed || "The check is not available yet. Restart MINA Studio to turn it on." });
    else if (found.problems.length) setMessage({ text: `Fix the schema first: ${found.problems[0].message}` });
    else { setResult(found); if (found.documentValid) setMessage({ text: "The document matches the schema.", good: true }); else if (hint) setMessage({ text: hint }); }
  };
  const example = () => {
    try {
      const made = exampleDocument(model, model.format === "xsd" ? start?.path : undefined);
      onChange(made.text);
      void validate(made.text, made.notes.find(note => /no document can match|no root element/.test(note)) || "The example cannot follow every rule, such as a pattern. Correct the lines below.");
    } catch (error) { setMessage({ text: error instanceof Error ? error.message : String(error) }); }
  };
  const problems = result?.documentProblems || [];
  return <div className="xs-test">
    <div className="xs-create-bar">
      {elements.length > 1 && <label>Element<select value={start?.name} onChange={event => setRoot(event.target.value)}>{elements.map(item => <option key={item.path}>{item.name}</option>)}</select></label>}
      <button type="button" onClick={example}><Sparkles/> Make an example</button>
      <button type="button" className="primary" disabled={busy || !value.trim()} onClick={() => void validate()}><CheckCircle2/> {busy ? "Checking…" : "Check document"}</button>
      <span role="status" className={message?.good ? "xs-good" : "xs-error"}>{message?.text || (problems.length ? `${problems.length} ${problems.length === 1 ? "problem" : "problems"} found` : "")}</span>
    </div>
    <CodeBox label="Document to check" format={model.format} value={value} jump={jump} placeholder={`Paste ${model.format === "xsd" ? "an XML" : "a JSON"} document here, or make an example.`} marks={problems.flatMap(item => item.line ? [item.line] : [])}
      onChange={text => { turn.current += 1; setBusy(false); setResult(undefined); setMessage(undefined); onChange(text); }}/>
    {problems.length > 0 && <ul className="xs-problems">{problems.map((item, index) => <li key={index}><button type="button" disabled={!item.line} onClick={() => setJump({ line: item.line!, at: Date.now() })}>{item.line ? <b>Line {item.line}</b> : null} {item.message}</button></li>)}</ul>}
  </div>;
}
