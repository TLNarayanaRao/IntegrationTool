// A setting that can take its value from the environment's properties. Every text
// box of the Configuration and Advanced tabs uses it, so no value has to be typed in place.
import { createContext, useContext, useRef, useState, type ReactNode, type RefObject } from "react";
import DataNodeIcon from "./DataNodeIcon";
import { fillProperties, propertyDisplay, propertyPath, propertyReference, propertyReferences } from "./propertyNames";
import type { Property } from "./propertyValues";
import { studioObjectName } from "./studioObjectName";
import { PropertiesIcon } from "./VariableIcons";
import "./property-field.css";

type TextBox = HTMLInputElement | HTMLTextAreaElement;
type PropertySource = {
  properties: Property[];
  /** Starts the suggested name of a property made from a setting. */
  owner?: string;
  /** Adds the property to every environment. Gives the reason when it cannot. */
  create?: (property: Property) => string;
  /** The project's own functions, offered in mapping fields. */
  functions?: Array<{ name: string; parameters: string[]; expression?: string }>;
  /** Name of the environment the properties belong to. */
  environment?: string;
  /** Task input of the last Studio run, to start the values a mapping is tried with. */
  lastInput?: unknown;
};
export const PropertyContext = createContext<PropertySource>({ properties: [] });

/** Settings the runtime uses exactly as written (runtime.py resolve_activity_config): code, schemas and rules. */
export const literalSettings: ReadonlySet<string> = new Set(["script", "libraries", "outputs", "sourceSchema", "mappings", "inputMappings",
  "targetSchema", "targetSchemaText", "sourceSchemaText", "schemaText", "interfaceSchemaText", "lookupTables", "testCases", "templateHistory",
  "customFunctions", "contractBaseline", "xmlSource", "xmlStylesheet", "xmlNamespaces", "xmlVariables", "sourceTypeOverrides", "sourceCoercions"]);

export const propertyExpression = (key: string) => `\${properties.${key}}`;
const isExpression = (text: string) => text.trimStart().startsWith("${");
const wholeReference = (text: string) => /^\$\{([^{}]+)\}$/.exec(text.trim())?.[1];

/** The value a number box stores for its text: an expression stays text, and text that is no number clears it. */
export function numberSetting(text: string, empty: unknown = undefined): unknown {
  if (isExpression(text)) return text;
  const value = Number(text);
  return text.trim() === "" || Number.isNaN(value) ? empty : value;
}

const kinds = (type: string, secret?: boolean) => secret ? ["password", "string"]
  : type === "number" ? ["integer", "long", "number"]
  : type === "textarea" ? ["string", "json", "dateTime", "integer", "long", "number"]
  : ["string", "dateTime", "integer", "long", "number"];

/** What a setting becomes at run time in this environment. Nothing when it uses no property. */
export function propertyResolution(text: string, properties: Property[], secret = false): { text: string; missing?: boolean } | undefined {
  if (!text.includes("${")) return undefined;
  const byKey = new Map(properties.map(item => [item.key, item]));
  const keys = new Set(byKey.keys());
  const names = [...new Set(propertyReferences(text, keys))];
  if (!names.length) return undefined;
  const missing = names.filter(name => !keys.has(name));
  if (missing.length) return { missing: true, text: `No property named ${missing.join(", ")} in this environment` };
  const whole = wholeReference(text);
  const reference = whole && propertyReference(whole, keys);
  if (reference) {
    const property = byKey.get(reference.key)!;
    return { text: `${reference.key}${reference.suffix} = ${propertyDisplay({ ...property, value: reference.suffix ? propertyPath(property.value, reference.suffix) : property.value }, secret)}` };
  }
  if (secret || names.some(name => byKey.get(name)!.data_type === "password") || text.length > 300 || text.includes("\n")) return undefined;
  return { text: `= ${String(fillProperties(text, new Map(properties.map(item => [item.key, item.value]))) ?? "")}` };
}

/** The button beside a setting that lists the environment's properties. */
export function PropertyPicker({ label, name, type = "text", secret, text, onChange, box, insertFirst = false }: {
  label: string; name?: string; type?: string; secret?: boolean; text: string;
  onChange: (text: string) => void; box: RefObject<TextBox | null>; insertFirst?: boolean;
}) {
  const { properties, owner, create } = useContext(PropertyContext);
  const panel = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false), [search, setSearch] = useState(""), [insert, setInsert] = useState(insertFirst);
  const [draft, setDraft] = useState(""), [error, setError] = useState("");
  // Text around a property can be kept (https://${properties.host}/orders). A number or a secret is one value.
  const mixes = type !== "number" && !secret && !!text.trim() && !wholeReference(text);
  const inserting = mixes && insert;
  const query = search.trim().toLowerCase();
  const listed = open ? properties.filter(item => kinds(type, secret).includes(item.data_type) && (!query || item.key.toLowerCase().includes(query))) : [];
  const close = () => { if (panel.current) { panel.current.open = false; panel.current.querySelector("summary")?.focus(); } };
  const choose = (key: string) => {
    const expression = propertyExpression(key), target = box.current;
    if (inserting) {
      const start = target?.selectionStart ?? text.length, end = target?.selectionEnd ?? start;
      onChange(text.slice(0, start) + expression + text.slice(end));
    } else onChange(expression);
    close();
  };
  // Text that already names a property or variable is not copied into a new property.
  const kept = text.includes("${") || inserting ? "" : text;
  const make = () => {
    const key = studioObjectName(draft);
    if (!key || /[{}$]/.test(key)) { setError("Enter a property name without $, { or }."); return; }
    const number = type === "number" && kept.trim() ? Number(kept) : NaN;
    const problem = create!({
      key, value: Number.isNaN(number) ? kept : number,
      data_type: secret ? "password" : type === "number" ? (Number.isNaN(number) || Number.isInteger(number) ? "integer" : "number") : "string",
    });
    if (problem) { setError(problem); return; }
    choose(key);
  };
  return <details ref={panel} className="configuration-property-picker" onToggle={event => {
    const shown = event.currentTarget.open;
    setOpen(shown);
    if (!shown) return;
    setSearch(""); setError(""); setInsert(insertFirst);
    setDraft(studioObjectName([owner, name || label].filter(Boolean).join(".")));
    const details = event.currentTarget;
    window.setTimeout(() => details.querySelector<HTMLInputElement>("input")?.focus(), 0);
  }} onKeyDown={event => { if (event.key === "Escape" && open) { event.preventDefault(); event.stopPropagation(); close(); } }}>
    <summary aria-label={`Browse environment properties for ${label}`} title={`Use an environment property for ${label}`}><DataNodeIcon/></summary>
    {open && <div>
      <header><PropertiesIcon aria-hidden="true" size={16}/><span><b>ENVIRONMENT PROPERTY</b><small>{label}</small></span></header>
      <input aria-label={`Search properties for ${label}`} value={search} placeholder="Search active environment…" onChange={event => setSearch(event.target.value)}
        onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); if (listed.length) choose(listed[0].key); } }}/>
      {mixes && <div className="property-insert-mode" role="group" aria-label="How to use the property">
        <button type="button" aria-pressed={!insert} onClick={() => setInsert(false)}>Replace the value</button>
        <button type="button" aria-pressed={insert} onClick={() => setInsert(true)}>Insert at the cursor</button>
      </div>}
      <section>{listed.map(item => <button type="button" key={item.key} onClick={() => choose(item.key)}>
        <PropertiesIcon aria-hidden="true" size={14}/><span><b>{item.key}</b><small>{item.data_type} · {propertyDisplay(item, secret).slice(0, 120)}</small></span>
      </button>)}{!listed.length && <p>No compatible properties match.</p>}</section>
      {create && <div className="property-create">
        <b>New property</b>
        <span><input aria-label={`New property name for ${label}`} value={draft} spellCheck={false} onChange={event => { setDraft(event.target.value); setError(""); }}
          onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); make(); } }}/>
        <button type="button" onClick={make}>Create and use</button></span>
        <small>{!kept ? "Added empty to every environment. Set its values in Properties."
          : secret ? "The current value moves to this environment only. Set the others in Properties."
          : "The current value is copied to every environment. Change it for each one in Properties."}</small>
        {error && <small role="alert" className="property-missing">{error}</small>}
      </div>}
    </div>}
  </details>;
}

export default function PropertyField({ label, name, value, onChange, type = "text", secret, readOnly, disabled, placeholder, min, max, step, list, empty, asText, spellCheck, children }: {
  label: string; name?: string; value: unknown; onChange: (value: any) => void;
  type?: "text" | "number" | "textarea" | "datetime-local"; secret?: boolean; readOnly?: boolean; disabled?: boolean;
  placeholder?: string; min?: number; max?: number; step?: number | "any"; list?: string;
  /** What an emptied number box stores. */
  empty?: unknown;
  /** Keep a number as the typed text. */
  asText?: boolean;
  spellCheck?: boolean; children?: ReactNode;
}) {
  const { properties } = useContext(PropertyContext);
  const box = useRef<TextBox>(null);
  const text = typeof value === "object" && value !== null ? JSON.stringify(value, null, 2) : String(value ?? "");
  const change = (next: string) => onChange(type === "number" && !asText ? numberSetting(next, empty) : next);
  const plain = readOnly || disabled || !!name && literalSettings.has(name);
  const resolution = plain ? undefined : propertyResolution(text, properties, secret);
  const shared = { value: text, readOnly, disabled, placeholder, spellCheck, onChange: (event: { target: TextBox }) => change(event.target.value) };
  const control = type === "textarea" ? <textarea ref={box as RefObject<HTMLTextAreaElement>} {...shared}/>
    : <input ref={box as RefObject<HTMLInputElement>} {...shared} list={list} min={min} max={max} step={step} autoComplete={secret ? "off" : undefined}
      type={isExpression(text) ? "text" : secret ? "password" : type}/>;
  if (plain) return <>{control}{children}</>;
  return <span className={`configuration-property-field${type === "textarea" ? " property-text-field" : ""}`}>
    {control}
    <PropertyPicker label={label} name={name} type={type} secret={secret} text={text} onChange={change} box={box} insertFirst={type === "textarea"}/>
    {resolution && <small className={`configuration-property-resolution${resolution.missing ? " property-missing" : ""}`} title={resolution.text}
      role={resolution.missing ? "alert" : undefined}>{resolution.text}</small>}
    {children}
  </span>;
}
