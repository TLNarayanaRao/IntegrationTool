import { useEffect, useRef, useState } from "react";
import { ClipboardCopy, Plus, Trash2, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { PASSWORD_PREFIX } from "./PasswordTool";
import { projectReferences } from "./projectSearch";
import { askToDelete } from "./deletePrompt";
import { studioObjectName } from "./studioObjectName";
import { planPropertyEditorSave, type RefactorProject } from "./studioRefactor";
import { PropertiesIcon } from "./VariableIcons";
import "./property-editor.css";
import { lostNumber } from "./exactNumbers";
import { pickerDateTime, propertyViewError, typedPropertyValue, type Property, type PropertyType } from "./propertyValues";
export type { Property, PropertyType };
type Row = Property & { original?: string };

const TYPES: PropertyType[] = ["string", "integer", "long", "number", "boolean", "dateTime", "password", "json"];

const convertValue = (value: any, type: PropertyType) => {
  if (type === "boolean") return typeof value === "boolean" ? value : ["true", "1", "yes", "on"].includes(String(value).toLowerCase());
  // Text that is not a number stays visible, so Apply can explain it.
  if (["integer", "long", "number"].includes(type)) { try { return typedPropertyValue({ key: "", value: String(value ?? ""), data_type: type }).value; } catch { return value; } }
  if (type === "json" && typeof value === "string") return typedPropertyValue({ key: "", value, data_type: type }).value;
  return value == null ? "" : value;
};

export default function PropertyEditorDialog({ environment, properties, project, initialProperty, onClose, onSave }: {
  environment: string; properties: Property[]; project: RefactorProject; initialProperty?: string;
  onClose: () => void;
  /** `apply` rebuilds the project from the current one; `summary` describes renames, if any. */
  onSave: (apply: <P extends RefactorProject>(current: P) => P, summary: string) => void;
}) {
  const [draft, setDraft] = useState<Row[]>(() => properties.map(item => ({ ...item, original: item.key }))),
    [mode, setMode] = useState<"table" | "json" | "plain">("table"),
    [text, setText] = useState(""),
    [error, setError] = useState(""),
    [dirty, setDirty] = useState(false),
    [filter, setFilter] = useState("");
  const wanted = filter.trim().toLowerCase();
  const shows = (row: Row) => !wanted || row.key.toLowerCase().includes(wanted) ||
    (row.data_type !== "password" && String(typeof row.value === "object" ? JSON.stringify(row.value) : row.value).toLowerCase().includes(wanted));
  const focusedProperty = useRef<HTMLInputElement>(null);
  useEffect(() => {
    focusedProperty.current?.scrollIntoView({ block: "nearest" });
    focusedProperty.current?.focus({ preventScroll: true });
  }, [initialProperty]);
  const edit = (change: (rows: Row[]) => Row[]) => { setDirty(true); setDraft(change); };
  const close = () => {
    if (dirty && !window.confirm(`Discard your changes to ${environment}.properties?`)) return;
    onClose();
  };
  const switchMode = (next: "table" | "json" | "plain") => {
    let rows = draft;
    if (mode !== "table" && next !== mode) {
      // Keep edits made in the JSON or plain text view.
      try { rows = parseText(); setDraft(rows); }
      catch (e: any) { setError(e.message); return; }
    }
    const problem = next === "table" ? "" : propertyViewError(rows, next);
    if (problem) { setError(problem); return; }
    setMode(next);
    setError("");
    setText(next === "json"
      ? JSON.stringify(Object.fromEntries(rows.map(p => [p.key, { value: p.value, type: p.data_type }])), null, 2)
      : next === "plain"
        ? rows.map(p => `${p.key}:${p.data_type}=${typeof p.value === "object" ? JSON.stringify(p.value) : p.value}`).join("\n")
        : "");
  };
  // Text views carry no row identity: a key is matched with the row of the same name.
  const parseText = (): Row[] => {
    const originals = new Set(draft.map(row => row.original).filter(Boolean));
    const withOriginal = (item: Property): Row => ({ ...item, original: originals.has(item.key) ? item.key : undefined });
    if (mode === "json") {
      let data: any;
      try { data = JSON.parse(text); }
      catch (e: any) { throw new Error(`This is not valid JSON. ${e.message}`); }
      const lost = lostNumber(text);
      if (lost) throw new Error(`${lost} has too many digits for this view. Put it in quotes; its type still makes it a number.`);
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("Enter a JSON object of properties.");
      return Object.entries(data).map(([key, item]: any) => withOriginal({
        key,
        value: item && typeof item === "object" && "value" in item ? item.value : item,
        data_type: (TYPES.includes(item?.type) ? item.type : "string") as PropertyType,
      }));
    }
    return text.split(/\r?\n/).filter(line => line.trim()).map(line => {
      const match = line.match(/^([^:=]+)(?::(string|integer|long|number|boolean|dateTime|password|json))?=(.*)$/);
      if (!match) throw new Error(`Invalid line: ${line}`);
      // Values stay text here; Apply converts and checks them by type (typedPropertyValue).
      // Converting here turned "3x" into NaN, which was saved as null.
      return withOriginal({ key: match[1].trim(), value: match[3], data_type: (match[2] || "string") as PropertyType });
    });
  };
  const commit = async () => {
    try {
      const rows = mode === "table" ? draft : parseText();
      const existingKeys = new Set(properties.map(item => item.key));
      const keys = new Set<string>();
      const items: Property[] = rows.map(({ original: _original, ...item }) => {
        const key = existingKeys.has(item.key.trim()) ? item.key.trim() : studioObjectName(item.key);
        if (!key) throw new Error("Enter a property name.");
        if (keys.has(key)) throw new Error(`Property ${key} already exists.`);
        keys.add(key);
        return typedPropertyValue({ ...item, key });
      });
      const originals = rows.map(row => row.original);
      const removed = properties.map(item => item.key).filter(key => !originals.includes(key) && !keys.has(key));
      const used = removed.flatMap(key => {
        return projectReferences(project as unknown as Parameters<typeof projectReferences>[0], { kind: "property", id: key })
          .map(row => ({ ...row, key: `${key}:${row.key}`, detail: removed.length > 1 ? `${row.detail} · uses ${key}` : row.detail }));
      });
      if (used.length && !await askToDelete({
        title: removed.length === 1 ? `Delete the property “${removed[0]}”?` : `Delete ${removed.length} properties?`,
        message: `You removed ${removed.length === 1 ? "it" : "them"} from ${environment}.properties.`, references: used,
        consequence: `They have no value when the project runs with ${environment}.` })) return;
      const plan = planPropertyEditorSave(project, environment, items, originals);
      if (!plan.project) throw new Error(plan.error);
      const summary = plan.renamed.length
        ? `Renamed ${plan.renamed.map(([from, to]) => `${from} → ${to}`).join(", ")} and updated ${plan.changes} reference${plan.changes === 1 ? "" : "s"} in all environments.${plan.warnings.length ? ` ${plan.warnings.join(" ")}` : ""}`
        : "";
      onSave(current => {
        const again = planPropertyEditorSave(current, environment, items, originals);
        return again.project ?? { ...current, properties: { ...current.properties, [environment]: items } };
      }, summary);
    } catch (e: any) {
      // The row to correct must not stay hidden by the search.
      setFilter("");
      setError(e.message);
    }
  };
  return (
    <ModalLayer className="modal-backdrop" onEscape={close}>
      <div className="runtime-modal property-editor-modal" role="dialog" aria-modal="true" aria-label={`${environment}.properties`}>
        <header>
          <div>
            <PropertiesIcon aria-hidden="true"/>
            <span>
              <b>{environment}.properties</b>
              <small>Application environment properties</small>
            </span>
          </div>
          <button type="button" aria-label="Close properties" onClick={close}>×</button>
        </header>
        <div className="property-mode-tabs" role="tablist">
          {(["table", "json", "plain"] as const).map(item => <button key={item} type="button" role="tab" aria-selected={mode === item}
            className={mode === item ? "active" : ""} onClick={() => switchMode(item)}>
            {item === "table" ? "Key / Value" : item === "json" ? "JSON" : "Plain text"}
          </button>)}
        </div>
        {mode === "table" ? (
          <main className="property-grid">
            {draft.length > 8 && <div className="property-filter"><input type="search" value={filter} placeholder="Find a property by name or value"
              aria-label="Find a property" onChange={event => setFilter(event.target.value)}/>
              <small role="status">{wanted ? `${draft.filter(shows).length} of ${draft.length}` : `${draft.length} properties`}</small></div>}
            <header>
              <b>Key</b>
              <b>Value</b>
              <b>Data type</b>
              <span />
            </header>
            {draft.map((p, i) => {
              if (!shows(p)) return null;
              const encrypted = p.data_type === "password" && typeof p.value === "string" && p.value.startsWith(PASSWORD_PREFIX)
                && /^[A-Za-z\d_-]{98,}={0,2}$/.test(p.value.slice(PASSWORD_PREFIX.length));
              const changeValue = (value: string) => edit(current => current.map((item, index) => index === i ? { ...item, value } : item));
              const label = p.key || `new property ${i + 1}`;
              return (
              <div key={i}>
                <input
                  ref={p.key === initialProperty ? focusedProperty : undefined}
                  value={p.key}
                  aria-label={`Name of ${label}`}
                  title={p.original && p.original !== p.key ? `Renaming ${p.original}: references are updated when you apply` : undefined}
                  placeholder="property.name"
                  autoFocus={!p.key && !p.original}
                  onChange={e => edit(x => x.map((v, j) => j === i ? { ...v, key: e.target.value } : v))}
                />
                {encrypted ? <div className="saved-password-property">
                  <input type="password" aria-label={`Replace password for ${p.key}`} autoComplete="new-password" value=""
                    placeholder="Encrypted · type to replace" onChange={event => changeValue(event.target.value)}/>
                  <button type="button" title="Copy encrypted value" aria-label={`Copy encrypted value for ${p.key}`} onClick={async () => {
                    try { await navigator.clipboard.writeText(String(p.value)); setError(""); }
                    catch { setError("Clipboard unavailable. Copy the encrypted value from the JSON tab."); }
                  }}><ClipboardCopy aria-hidden="true"/></button>
                  <button type="button" title="Clear password" aria-label={`Clear password for ${p.key}`} onClick={() => changeValue("")}><X aria-hidden="true"/></button>
                </div> : <input
                  type={p.data_type === "password" ? "password" : p.data_type === "dateTime" && pickerDateTime(p.value) ? "datetime-local" : "text"}
                  aria-label={`Value of ${label}`}
                  value={typeof p.value === "object" ? JSON.stringify(p.value) : String(p.value)}
                  autoComplete={p.data_type === "password" ? "new-password" : undefined}
                  onChange={event => changeValue(event.target.value)}
                />}
                <select
                  aria-label={`Data type of ${label}`}
                  value={p.data_type}
                  onChange={e => edit(x => x.map((v, j) => j === i
                    ? { ...v, data_type: e.target.value as PropertyType, value: convertValue(v.value, e.target.value as PropertyType) } : v))}
                >
                  {TYPES.map(type => <option key={type}>{type}</option>)}
                </select>
                <button type="button" aria-label={`Delete ${label}`} title={`Delete ${label}`}
                  onClick={() => edit(x => x.filter((_, j) => j !== i))}>
                  <Trash2 aria-hidden="true"/>
                </button>
              </div>
            ); })}
            <button type="button" className="add-property" onClick={() => { setFilter(""); edit(x => [...x, { key: "", value: "", data_type: "string" }]); }}>
              <Plus aria-hidden="true"/> Add property
            </button>
          </main>
        ) : (
          <textarea
            className="property-source"
            aria-label={`${environment}.properties as ${mode === "json" ? "JSON" : "plain text"}`}
            value={text}
            onChange={e => { setDirty(true); setText(e.target.value); }}
            spellCheck={false}
          />
        )}
        {error && <div className="editor-error" role="alert">{error}</div>}
        <footer>
          <span>
            Reference as <code>{"${properties.key}"}</code>. Renaming a key updates its references.
          </span>
          <button type="button" onClick={close}>Cancel</button>
          <button type="button" className="primary" onClick={commit}>Apply</button>
        </footer>
      </div>
    </ModalLayer>
  );
}
