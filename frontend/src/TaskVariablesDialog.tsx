import { useLayoutEffect, useRef, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { SharedVariableIcon, TaskVariableIcon } from "./VariableIcons";
import { isXsdSchema } from "./schemaAssets";
import { xsdStructures } from "./xsdSelection";
import { newStudioId } from "./studioObjectName";
import "./task-variables.css";

type JSONValue = string | number | boolean | null | JSONValue[] | { [key: string]: JSONValue };
const dataTypes = [
  ["any", "Any JSON value"], ["string", "String"], ["integer", "Integer"], ["number", "Number"],
  ["boolean", "Boolean"], ["object", "Object"], ["array", "Array"],
] as const;
type VariableType = (typeof dataTypes)[number][0];
export type TaskVariable = { name: string; value: JSONValue; data_type?: VariableType; schema_id?: string; schema_root?: string };
export type SharedVariableScope = "application" | "job";
export type SharedVariable = TaskVariable & { id?: string; scope: SharedVariableScope };
type SchemaChoice = { id: string; name: string; source_path?: string; content: string; sample?: boolean };
type EditorProps = {
  taskName: string;
  variables: (TaskVariable & Partial<Pick<SharedVariable, "id" | "scope">>)[];
  schemas: SchemaChoice[];
  referenceOwners?: (name: string, scope?: SharedVariableScope, id?: string) => string[];
  onSave: (variables: EditorProps["variables"]) => void;
  onClose: () => void;
  readOnly?: boolean;
  shared?: boolean;
  taskOwner?: {
    id: string;
    choices: {id: string; label: string}[];
    onChange: (id: string) => void;
  };
};
const schemaPath = (schema: SchemaChoice) => schema.source_path || schema.name;
const xmlSchema = (schema?: SchemaChoice) => !!schema && (/\.(xml|xsd)$/i.test(schemaPath(schema)) || isXsdSchema(schema.content));

function initialValueType(value: JSONValue, selected: VariableType) {
  if (selected === "any") return true;
  if (selected === "object") return value !== null && typeof value === "object" && !Array.isArray(value);
  if (selected === "array") return Array.isArray(value);
  if (selected === "integer") return typeof value === "number" && Number.isSafeInteger(value);
  return typeof value === selected;
}

export default function TaskVariablesDialog({ taskName, variables, schemas, referenceOwners, onSave, onClose, readOnly, shared, taskOwner }: EditorProps) {
  const title = `${shared ? "Shared Variables" : "Task Variables"} · ${taskName}`;
  const [draft, setDraft] = useState(() => variables.map(({ id, name, value, data_type, schema_id, schema_root, scope }) => ({
    rowKey: newStudioId(),
    name, dataType: data_type ?? "any" as VariableType, schemaId: schema_id || "", schemaRoot: schema_root || "",
    id: id || (shared ? `${scope || "application"}:${name}` : ""),
    scope: scope ?? "application" as SharedVariableScope,
    text: xmlSchema(schemas.find(schema => schema.id === schema_id)) && typeof value === "string" ? value : JSON.stringify(value, null, 2),
  })));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [edited, setEdited] = useState(false);
  const validation = useRef<AbortController | null>(null);
  const pendingFocus = useRef("");
  const newNameInput = useRef<HTMLInputElement>(null);
  useLayoutEffect(() => {
    if (!pendingFocus.current) return;
    pendingFocus.current = "";
    newNameInput.current?.focus();
  }, [draft]);
  const close = () => {
    validation.current?.abort();
    onClose();
  };
  const choices = schemas.filter(schema => /\.(json|xml|xsd|schema)$/i.test(schemaPath(schema)));
  const changeDraft = (rows: typeof draft) => {setDraft(rows); setError(""); setEdited(true);};
  const edit = (index: number, change: Partial<typeof draft[number]>) => {
    changeDraft(draft.map((row, i) => i === index ? { ...row, ...change } : row));
  };
  const add = () => {
    const rowKey = newStudioId();
    pendingFocus.current = rowKey;
    changeDraft([...draft, {rowKey, id: shared ? `shared-variable-${rowKey}` : "", name: "", dataType: "any",
      text: "null", schemaId: "", schemaRoot: "", scope: "application"}]);
  };
  const save = async () => {
    if (busy || readOnly) return;
    const names = new Set<string>();
    const entries: EditorProps["variables"] = [];
    const variableKey = (name: string, scope?: SharedVariableScope) => shared ? `${scope || "application"}:${name}` : name;
    for (const { id, name, text, dataType, schemaId, schemaRoot, scope } of draft) {
      const key = name.trim();
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) {
        setError("Variable names must start with a letter or underscore and contain only letters, digits, and underscores.");
        return;
      }
      if (names.has(variableKey(key, scope))) {
        setError(`A variable named "${key}" already exists in ${shared ? `the ${scope} scope` : "this task"}.`);
        return;
      }
      names.add(variableKey(key, scope));
      try {
        const value = xmlSchema(choices.find(schema => schema.id === schemaId)) ? text : JSON.parse(text, (_key, item) => {
          if (typeof item === "number" && !Number.isFinite(item)) throw new Error();
          return item;
        });
        if (!initialValueType(value, dataType)) {
          setError(`Initial value for "${key}" must match the selected type (${dataType}).`);
          return;
        }
        entries.push({ name: key, value, data_type: dataType,
          ...(shared ? {id, scope} : {}),
          ...(schemaId ? {schema_id: schemaId, schema_root: schemaRoot} : {}) });
      } catch {
        setError(`Enter a valid JSON initial value for "${key}". Put text in double quotes.`);
        return;
      }
    }
    for (const variable of variables) {
      const id = variable.id || (shared ? variableKey(variable.name, variable.scope) : undefined);
      if (shared ? entries.some(entry => entry.id === id) : names.has(variableKey(variable.name))) continue;
      const references = referenceOwners?.(variable.name, variable.scope, id) || [];
      if (references.length) {
        setError(`"${variable.name}" is used by ${references.join(", ")}. Update those references before changing or removing its declaration.${shared ? "" : " To rename it everywhere at once, use Project Search, choose Variable, then Rename…."}`);
        return;
      }
    }
    setError("");
    setBusy(true);
    const request = new AbortController();
    validation.current = request;
    try {
      if (shared || entries.some(variable => variable.schema_id)) {
        const response = await fetch(shared ? "/api/shared-variables/validate" : "/api/task-variables/validate", {method: "POST", headers: {"content-type": "application/json"},
          signal: request.signal, body: JSON.stringify({variables: entries, schemas: choices})});
        if (!response.ok) {
          const result = await response.json();
          throw new Error(typeof result.detail === "string" ? result.detail : "Could not validate the selected schemas.");
        }
      }
      if (!request.signal.aborted) onSave(entries);
    } catch (failure) {
      if (!request.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not validate variables.");
    } finally {
      if (!request.signal.aborted) setBusy(false);
    }
  };

  return <ModalLayer onKeyDown={event => {
    event.stopPropagation();
    if (event.key === "Escape") close();
  }}><form className="runtime-modal task-variables-dialog" role="dialog" aria-modal="true" aria-label={title}
      onSubmit={event => { event.preventDefault(); void save(); }}>
      <header><b className="resource-icon-label">{shared ? <SharedVariableIcon/> : <TaskVariableIcon aria-hidden="true"/>}{title}</b>
        <button type="button" aria-label={shared ? "Close shared variables" : "Close task variables"} onClick={close}>×</button></header>
      <main className="task-variable-fields">
        {taskOwner && <label className="task-variable-owner">
          Owning task
          <select value={taskOwner.id} disabled={busy || edited} onChange={event => taskOwner.onChange(event.target.value)}>
            {taskOwner.choices.map(choice => <option key={choice.id} value={choice.id}>{choice.label}</option>)}
          </select>
          {edited && <small>Save or cancel to switch tasks.</small>}
        </label>}
        <fieldset className="task-variable-list" disabled={busy || readOnly}>
          <p className="task-variable-intro">{shared ? "Get and Set Shared Variable use the scope chosen here." : "Each invocation of the owning task gets its own initial values. Use Assign to update a variable."}</p>
          {draft.map((row, index) => {
            const schema = choices.find(choice => choice.id === row.schemaId);
            const xml = xmlSchema(schema);
            const roots = schema ? xsdStructures(schema.content).filter(item => item.kind === "Element") : [];
            const rootValue = roots.some(root => root.id === `element|{}${row.schemaRoot}`) ? `{}${row.schemaRoot}` : row.schemaRoot;
            return <div className="task-variable-row" key={row.rowKey}>
              <div className="task-variable-metadata">
                <label><span className="resource-icon-label">{shared ? <SharedVariableIcon scope={row.scope}/> : <TaskVariableIcon aria-hidden="true"/>}Variable name</span>
                  <input ref={row.rowKey === pendingFocus.current ? newNameInput : undefined}
                  value={row.name} onChange={event => edit(index, { name: event.target.value })}/></label>
                <label>Data type<select value={row.dataType} disabled={xml} onChange={event => edit(index, {dataType: event.target.value as VariableType})}>
                  {dataTypes.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select></label>
                {shared && <label>Scope<select value={row.scope} onChange={event => edit(index, {scope: event.target.value as SharedVariableScope})}>
                  <option value="application">Application</option><option value="job">Job</option>
                </select></label>}
                <button className="task-variable-remove" type="button" title="Remove variable" aria-label={row.name ? `Remove ${row.name}` : "Remove variable"}
                  onClick={() => changeDraft(draft.filter((_, i) => i !== index))}><Trash2 aria-hidden="true"/></button>
              </div>
              <div className="task-variable-source">
                <label>{shared ? "Value source" : "Schema"}<select value={row.schemaId} onChange={event => {
                  const selected = choices.find(choice => choice.id === event.target.value);
                  const selectedRoot = selected && xsdStructures(selected.content).find(root => root.kind === "Element");
                  const useXml = xmlSchema(selected);
                  edit(index, {schemaId: event.target.value, schemaRoot: selectedRoot?.id.slice("element|".length) || "",
                    ...(useXml ? {dataType: "string" as const, text: xml ? row.text : ""} : xml ? {text: JSON.stringify(row.text)} : {})});
                }}>
                  <option value="">{shared ? "Constant (no schema)" : "No schema"}</option>
                  {row.schemaId && !schema && <option value={row.schemaId}>{row.schemaId} (missing)</option>}
                  {choices.map(choice => <option key={choice.id} value={choice.id}>{schemaPath(choice)}</option>)}
                </select></label>
                {schema && (schema.sample || /\.xml$/i.test(schemaPath(schema))) && !isXsdSchema(schema.content) &&
                  <button type="button" onClick={() => edit(index, {text: schema.content})}>Use sample value</button>}
                {!!roots.length && <label>XSD root<select value={rootValue || roots[0].id.slice("element|".length)}
                  onChange={event => edit(index, {schemaRoot: event.target.value})}>
                  {rootValue && !roots.some(root => root.id === `element|${rootValue}`) &&
                    <option value={rootValue}>{rootValue} (missing)</option>}
                  {roots.map(root => <option key={root.id} value={root.id.slice("element|".length)}>{root.name}</option>)}
                </select></label>}
              </div>
              <label className="task-variable-initial">Initial value ({xml ? "XML" : "JSON"})
                <textarea rows={3} spellCheck={false} value={row.text} onChange={event => edit(index, { text: event.target.value })}/>
              </label>
            </div>;
          })}
        </fieldset>
      </main>
      <footer>
        {error && <span role="alert">{error}</span>}
        {!readOnly && <button type="button" className="task-variable-add" onClick={add} disabled={busy}><Plus aria-hidden="true"/> Add variable</button>}
        <div className="task-variable-actions">
          <button type="button" onClick={close}>Cancel</button>
          <button className="primary" type="submit" disabled={busy || readOnly}>{busy ? "Validating…" : "Save variables"}</button>
        </div>
      </footer>
    </form></ModalLayer>;
}
