import { useDeferredValue, useMemo, useState } from "react";
import CodeBox from "./CodeBox";
import type { SchemaFormat } from "./model";
import { csvShapes, jsonShapes, outlineShapes, templates, writeSchema, xmlShapes } from "./shape";

const sources = [
  { id: "outline", label: "Type an outline", help: "One field per line. Indent the fields of a structure." },
  { id: "json", label: "From JSON", help: "Paste a sample. All items of a list are compared, so optional fields are found." },
  { id: "xml", label: "From XML", help: "Paste a sample. Attributes, lists and the namespace are found." },
  { id: "csv", label: "From CSV", help: "Paste a header line and some rows, also straight from a spreadsheet." },
] as const;
type Source = typeof sources[number]["id"];
const samples: Record<Source, string> = {
  outline: templates[0].outline,
  json: '{\n  "customer": {\n    "id": 1001,\n    "code": "007",\n    "phones": ["555-0100"]\n  }\n}', xml: '<customer id="1001">\n  <name>Asha</name>\n  <active>true</active>\n</customer>', csv: "id,name,since\n1001,Asha,2024-05-01",
};

/** Start a schema, or replace the open one, with as little typing as possible. */
export default function CreatePane({ fresh, format, setFormat, use, start }: {
  fresh: boolean; format: SchemaFormat; setFormat?: (format: SchemaFormat) => void; use: (text: string, notes: string[]) => void; start: () => void;
}) {
  const [source, setSource] = useState<Source>("outline"), [texts, setTexts] = useState<Partial<Record<Source, string>>>({}), [root, setRoot] = useState(""), [namespace, setNamespace] = useState<string>();
  const text = texts[source] ?? "", current = useDeferredValue(text);
  const made = useMemo(() => {
    if (!current.trim()) return undefined;
    try {
      const created = source === "outline" ? outlineShapes(current) : source === "json" ? jsonShapes(current) : source === "xml" ? xmlShapes(current) : csvShapes(current);
      return { ...writeSchema(format, created, { root: root.trim() || undefined, namespace }), namespace: created.namespace };
    } catch (error) { return { error: error instanceof Error ? error.message : String(error), line: (error as { line?: number }).line }; }
  }, [current, source, format, root, namespace]);
  const about = sources.find(item => item.id === source)!, error = made && "error" in made ? made : undefined, done = made && "text" in made ? made : undefined;
  return <div className="xs-create">
    <div className="xs-create-bar">
      {setFormat && <div className="xs-switch" role="group" aria-label="Schema format">
        <button type="button" aria-pressed={format === "xsd"} onClick={() => setFormat("xsd")}>XSD</button><button type="button" aria-pressed={format === "json"} onClick={() => setFormat("json")}>JSON Schema</button>
      </div>}
      <div className="xs-switch" role="group" aria-label="Create from">{sources.map(item => <button type="button" key={item.id} aria-pressed={source === item.id} onClick={() => setSource(item.id)}>{item.label}</button>)}</div>
      {fresh && <button type="button" onClick={start}>Start empty</button>}
    </div>
    <div className="xs-create-columns">
      <div className="xs-create-side">
        <p>{about.help}{source === "outline" && <> <code>?</code> optional, <code>*</code> list, <code>+</code> at least one, <code>@</code> attribute, <code>"A" | "B"</code> allowed values, <code>string(1..50)</code> length, <code>// text</code> description.</>}</p>
        <div className="xs-chips"><span>Examples</span>{source === "outline" ? templates.map(item => <button type="button" key={item.name} title={item.about} onClick={() => setTexts({ ...texts, outline: item.outline })}>{item.name}</button>)
          : <button type="button" onClick={() => setTexts({ ...texts, [source]: samples[source] })}>Show an example</button>}</div>
        <CodeBox label={about.label} format={source === "xml" ? "xsd" : "json"} value={text} placeholder={samples[source]} onChange={value => setTexts({ ...texts, [source]: value })} marks={error?.line ? [error.line] : []}/>
      </div>
      <div className="xs-create-side">
        <div className="xs-pair">
          <label>{format === "xsd" ? "Root element" : "Title"}<input value={root} placeholder="From the sample" onChange={event => setRoot(event.target.value)}/></label>
          {format === "xsd" && <label>Namespace (optional)<input value={namespace ?? done?.namespace ?? ""} placeholder="urn:company:orders" onChange={event => setNamespace(event.target.value.replace(/\s/g, ""))}/></label>}
        </div>
        <CodeBox label="Schema that will be created" format={format} value={done?.text || ""} readOnly placeholder="The schema appears here while you type."/>
        {done && done.notes.length > 0 && <ul className="xs-notes">{done.notes.slice(0, 6).map(note => <li key={note}>{note}</li>)}</ul>}
        {error && <p className="xs-error" role="alert">{error.line ? `Line ${error.line}: ` : ""}{error.error}</p>}
        <button type="button" className="primary" disabled={!done || current !== text} onClick={() => done && use(done.text, done.notes)}>{fresh ? "Create schema" : "Replace this schema"}</button>
      </div>
    </div>
  </div>;
}
