import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ClipboardCopy, Plus, Trash2 } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { askToDelete } from "./deletePrompt";
import type { DeleteReference } from "./deleteReferences";
import { SharedVariableIcon, TaskVariableIcon } from "./VariableIcons";
import { isXsdSchema } from "./schemaAssets";
import { xsdStructures } from "./xsdSelection";
import { newStudioId } from "./studioObjectName";
import { convertVariableText, variableText, variableValue, type JSONValue, type VariableType } from "./variableValues";
import "./task-variables.css";

const dataTypes: [VariableType, string][] = [
  ["any", "Any JSON value"], ["string", "String"], ["integer", "Integer"], ["number", "Number"],
  ["boolean", "Boolean"], ["object", "Object"], ["array", "Array"],
];
export type TaskVariable = { name: string; value: JSONValue; data_type?: VariableType; schema_id?: string; schema_root?: string };
export type SharedVariableScope = "application" | "job";
export type SharedVariable = TaskVariable & { id?: string; scope: SharedVariableScope };
type SchemaChoice = { id: string; name: string; source_path?: string; content: string; sample?: boolean };
type EditorProps = {
  taskName: string;
  variables: (TaskVariable & Partial<Pick<SharedVariable, "id" | "scope">>)[];
  schemas: SchemaChoice[];
  referenceOwners?: (name: string, scope?: SharedVariableScope, id?: string) => string[];
  /** Every place that uses a stored variable, for the delete pop-up. */
  references?: (name: string, id: string) => Promise<DeleteReference[]>;
  /** `originals[i]` is the name variable i had when the dialog opened. A returned sentence says why it was not saved. */
  onSave: (variables: EditorProps["variables"], originals: (string | undefined)[]) => void | Promise<string | void>;
  /** The variable to show first: a name, or a shared variable's ID. */
  initialVariable?: string;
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

export default function TaskVariablesDialog({ taskName, variables, schemas, referenceOwners, references, onSave, onClose, readOnly, shared, taskOwner, initialVariable }: EditorProps) {
  const title = `${shared ? "Shared Variables" : "Task Variables"} · ${taskName}`;
  const [draft, setDraft] = useState(() => variables.map(({ id, name, value, data_type, schema_id, schema_root, scope }) => {
    const dataType = data_type ?? "any" as VariableType;
    return {
      rowKey: newStudioId(), original: name as string | undefined,
      name, dataType, schemaId: schema_id || "", schemaRoot: schema_root || "",
      id: id || (shared ? `${scope || "application"}:${name}` : ""),
      scope: scope ?? "application" as SharedVariableScope,
      text: variableText(value, dataType, xmlSchema(schemas.find(schema => schema.id === schema_id))),
    };
  }));
  const [problem, setProblem] = useState<{ message: string; rowKey?: string; field?: "name" | "value" } | null>(null);
  const [busy, setBusy] = useState(false);
  const [edited, setEdited] = useState(false);
  const [filter, setFilter] = useState("");
  const [usages] = useState(() => new Map(draft.map(row => [row.rowKey, referenceOwners?.(row.original || "", row.scope, row.id) || []])));
  const validation = useRef<AbortController | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const pendingFocus = useRef<[string, string] | null>(null);
  const focusField = (rowKey: string, field: string) => {
    const control = form.current?.querySelector<HTMLElement>(`[data-row="${rowKey}"] [data-field="${field}"]`);
    control?.scrollIntoView({ block: "nearest" });
    control?.focus({ preventScroll: true });
  };
  useLayoutEffect(() => {
    if (!pendingFocus.current) return;
    const [rowKey, field] = pendingFocus.current;
    pendingFocus.current = null;
    focusField(rowKey, field);
  }, [draft, problem, filter]);
  useEffect(() => {
    const row = initialVariable && draft.find(item => (shared ? item.id : item.name) === initialVariable);
    // After the modal layer has placed its own first focus.
    const timer = row ? window.setTimeout(() => focusField(row.rowKey, "name"), 50) : 0;
    return () => { window.clearTimeout(timer); validation.current?.abort(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the dialog opens
  }, []);
  const close = () => {
    if (edited && !window.confirm(`Discard your changes to ${shared ? "the shared variables" : `the variables of ${taskName}`}?`)) return;
    validation.current?.abort();
    onClose();
  };
  const choices = schemas.filter(schema => /\.(json|xml|xsd|schema)$/i.test(schemaPath(schema)));
  const changeDraft = (rows: typeof draft) => {setDraft(rows); setProblem(null); setEdited(true);};
  const edit = (index: number, change: Partial<typeof draft[number]>) => {
    changeDraft(draft.map((row, i) => i === index ? { ...row, ...change } : row));
  };
  const add = (copy?: typeof draft[number]) => {
    const rowKey = newStudioId();
    let name = "";
    if (copy) for (let suffix = 2; !name || draft.some(row => row.name === name); suffix++) name = `${copy.name || "variable"}_${suffix}`;
    const row = {rowKey, original: undefined, id: shared ? `shared-variable-${rowKey}` : "", name,
      dataType: copy?.dataType ?? "string" as VariableType, text: copy?.text ?? "", schemaId: copy?.schemaId ?? "", schemaRoot: copy?.schemaRoot ?? "",
      scope: copy?.scope ?? "application" as SharedVariableScope};
    pendingFocus.current = [rowKey, "name"];
    setFilter("");
    changeDraft(copy ? draft.flatMap(item => item === copy ? [item, row] : [item]) : [...draft, row]);
  };
  // Used variables the user chose to delete anyway.
  const approved = useRef(new Set<string>());
  const remove = async (row: typeof draft[number]) => {
    const users = row.original ? await references?.(row.original, row.id) || [] : [];
    if (users.length) {
      if (!await askToDelete({ title: `Delete the ${shared ? "shared" : "task"} variable “${row.original}”?`, message: "It is deleted when you save.", references: users })) return;
      approved.current.add(row.original!);
    }
    changeDraft(draft.filter(item => item !== row));
  };
  const fail = (message: string, rowKey?: string, field: "name" | "value" = "name") => {
    if (rowKey) { pendingFocus.current = [rowKey, field]; setFilter(""); }
    setProblem({ message, rowKey, field });
  };
  const save = async () => {
    if (busy || readOnly) return;
    const names = new Set<string>();
    const entries: EditorProps["variables"] = [];
    const variableKey = (name: string, scope?: SharedVariableScope) => shared ? `${scope || "application"}:${name}` : name;
    for (const { rowKey, id, name, text, dataType, schemaId, schemaRoot, scope } of draft) {
      const key = name.trim();
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) {
        fail(`${key ? `"${key}" is not a valid name. ` : "Enter a variable name. "}Start with a letter or underscore and use only letters, digits, and underscores.`, rowKey);
        return;
      }
      if (names.has(variableKey(key, scope))) {
        fail(`A variable named "${key}" already exists in ${shared ? `the ${scope} scope` : "this task"}.`, rowKey);
        return;
      }
      names.add(variableKey(key, scope));
      try {
        entries.push({ name: key, value: variableValue(key, text, dataType, xmlSchema(choices.find(schema => schema.id === schemaId))), data_type: dataType,
          ...(shared ? {id, scope} : {}),
          ...(schemaId ? {schema_id: schemaId, schema_root: schemaRoot} : {}) });
      } catch (failure) {
        fail((failure as Error).message, rowKey, "value");
        return;
      }
    }
    // Renamed variables keep their references; only a removed one can break them.
    const remaining = new Set(draft.map(row => shared ? row.id : row.original));
    for (const variable of variables) {
      const id = variable.id || (shared ? variableKey(variable.name, variable.scope) : undefined);
      if (remaining.has(shared ? id : variable.name)) continue;
      const owners = approved.current.has(variable.name) ? [] : referenceOwners?.(variable.name, variable.scope, id) || [];
      if (owners.length) {
        fail(`"${variable.name}" is used by ${owners.join(", ")}. Update those references before removing it.`);
        return;
      }
    }
    setProblem(null);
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
      const refused = request.signal.aborted ? "" : await onSave(entries, draft.map(row => row.original));
      if (refused) setProblem({ message: refused });
    } catch (failure) {
      if (!request.signal.aborted) setProblem({ message: failure instanceof Error ? failure.message : "Could not validate variables." });
    } finally {
      if (!request.signal.aborted) setBusy(false);
    }
  };

  const shown = draft.map((row, index) => ({ row, index })).filter(({ row }) => !filter.trim() || row.name.toLowerCase().includes(filter.trim().toLowerCase()));
  return <ModalLayer onEscape={close} onKeyDown={event => { if (event.key !== "Escape") event.stopPropagation(); }}><form ref={form} className="runtime-modal task-variables-dialog" role="dialog" aria-modal="true" aria-label={title}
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
          {!draft.length && <p>No variables yet.{readOnly ? "" : " Choose Add variable to create one."}</p>}
          {draft.length > 5 && <label>Find a variable<input type="search" value={filter} onChange={event => setFilter(event.target.value)}/></label>}
          {!!draft.length && !shown.length && <p role="status">No variable name contains “{filter.trim()}”.</p>}
          {shown.map(({ row, index }) => {
            const schema = choices.find(choice => choice.id === row.schemaId);
            const xml = xmlSchema(schema);
            const roots = schema ? xsdStructures(schema.content).filter(item => item.kind === "Element") : [];
            const rootValue = roots.some(root => root.id === `element|{}${row.schemaRoot}`) ? `{}${row.schemaRoot}` : row.schemaRoot;
            const wrong = problem?.rowKey === row.rowKey ? problem.field : undefined;
            const users = usages.get(row.rowKey) || [];
            const kind = xml ? "XML" : row.dataType === "string" ? "text, without quotes" : ["integer", "number", "boolean"].includes(row.dataType) ? row.dataType : "JSON";
            return <div className="task-variable-row" key={row.rowKey} data-row={row.rowKey}>
              <div className="task-variable-metadata">
                <label><span className="resource-icon-label">{shared ? <SharedVariableIcon scope={row.scope}/> : <TaskVariableIcon aria-hidden="true"/>}Variable name</span>
                  <input data-field="name" aria-invalid={wrong === "name"} value={row.name} onChange={event => edit(index, { name: event.target.value })}/></label>
                <label>Data type<select value={row.dataType} disabled={xml} onChange={event => {
                  const next = event.target.value as VariableType;
                  edit(index, {dataType: next, text: convertVariableText(row.text, row.dataType, next)});
                }}>
                  {dataTypes.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select></label>
                {shared && <label>Scope<select value={row.scope} onChange={event => edit(index, {scope: event.target.value as SharedVariableScope})}>
                  <option value="application">Application</option><option value="job">Job</option>
                </select></label>}
                <span className="task-variable-row-actions"><button className="task-variable-remove" type="button" title="Duplicate variable" aria-label={row.name ? `Duplicate ${row.name}` : "Duplicate variable"}
                  onClick={() => add(row)}><ClipboardCopy aria-hidden="true"/></button>
                <button className="task-variable-remove" type="button" title="Remove variable" aria-label={row.name ? `Remove ${row.name}` : "Remove variable"}
                  onClick={() => void remove(row)}><Trash2 aria-hidden="true"/></button></span>
              </div>
              <div className="task-variable-source">
                <label>{shared ? "Value source" : "Schema"}<select value={row.schemaId} onChange={event => {
                  const selected = choices.find(choice => choice.id === event.target.value);
                  const selectedRoot = selected && xsdStructures(selected.content).find(root => root.kind === "Element");
                  const useXml = xmlSchema(selected);
                  edit(index, {schemaId: event.target.value, schemaRoot: selectedRoot?.id.slice("element|".length) || "",
                    ...(useXml ? {dataType: "string" as const, text: xml ? row.text : ""} : {})});
                }}>
                  <option value="">{shared ? "Constant (no schema)" : "No schema"}</option>
                  {row.schemaId && !schema && <option value={row.schemaId}>{row.schemaId} (missing)</option>}
                  {choices.map(choice => <option key={choice.id} value={choice.id}>{schemaPath(choice)}</option>)}
                </select></label>
                {schema && (schema.sample || /\.xml$/i.test(schemaPath(schema))) && !isXsdSchema(schema.content) &&
                  <button type="button" onClick={() => edit(index, {text: schema.content, ...(!xml && row.dataType === "string" ? {dataType: "any" as const} : {})})}>Use sample value</button>}
                {!!roots.length && <label>XSD root<select value={rootValue || roots[0].id.slice("element|".length)}
                  onChange={event => edit(index, {schemaRoot: event.target.value})}>
                  {rootValue && !roots.some(root => root.id === `element|${rootValue}`) &&
                    <option value={rootValue}>{rootValue} (missing)</option>}
                  {roots.map(root => <option key={root.id} value={root.id.slice("element|".length)}>{root.name}</option>)}
                </select></label>}
              </div>
              <label className="task-variable-initial">Initial value ({kind})
                {row.dataType === "boolean" && ["true", "false"].includes(row.text.trim())
                  ? <select data-field="value" value={row.text.trim()} onChange={event => edit(index, { text: event.target.value })}><option>true</option><option>false</option></select>
                  : <textarea data-field="value" aria-invalid={wrong === "value"} rows={["any", "object", "array"].includes(row.dataType) || xml ? 3 : 1} spellCheck={false} value={row.text}
                    onChange={event => edit(index, { text: event.target.value })}/>}
              </label>
              {row.original !== undefined && <small className="task-variable-usage" title={users.join("\n")}>{users.length
                ? `Used by ${users.slice(0, 3).join(", ")}${users.length > 3 ? ` and ${users.length - 3} more` : ""}${row.name.trim() && row.name.trim() !== row.original ? ". Saving updates these references to the new name." : ""}` : "Not used yet"}</small>}
            </div>;
          })}
        </fieldset>
      </main>
      <footer>
        {problem && <span role="alert">{problem.message}</span>}
        {!readOnly && <button type="button" className="task-variable-add" onClick={() => add()} disabled={busy}><Plus aria-hidden="true"/> Add variable</button>}
        <div className="task-variable-actions">
          <button type="button" onClick={close}>Cancel</button>
          <button className="primary" type="submit" disabled={busy || readOnly}>{busy ? "Validating…" : "Save variables"}</button>
        </div>
      </footer>
    </form></ModalLayer>;
}
