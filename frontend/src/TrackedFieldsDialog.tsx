import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Plus, Tags, Trash2 } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { newStudioId } from "./studioObjectName";
import { MAX_TRACKED_FIELDS, parseTrackedReference, trackedFieldBrowsedValue, trackedFieldProblems, trackedFieldSuggestions, type TrackedField } from "./trackedFields";
import { activityGroupVariables, DataSourcePane, upstreamActivitySources } from "./ActivityEditor";
import "./task-variables.css";
import "./tracked-fields.css";
import "./dialog-data-pane.css";

type TaskShape = {
  id: string; name: string;
  activities?: { id: string; name?: string; type?: string }[];
  task_variables?: { name: string }[];
  tracked_fields?: TrackedField[];
};

const presets: [string, string][] = [["orderNumber", "${input.orderNumber}"], ["customerId", "${input.customerId}"], ["invoiceNumber", "${input.invoiceNumber}"]];

/** Business keys recorded for every job of a task and searchable in the Control Plane Insight hub. */
export default function TrackedFieldsDialog({ task, project, readOnly, onSave, onClose }: {
  task: TaskShape; project?: any; readOnly?: boolean; onSave: (fields: TrackedField[]) => void; onClose: () => void;
}) {
  const listId = useId();
  const [draft, setDraft] = useState(() => (task.tracked_fields || []).map(field => ({ key: newStudioId(), ...field, mask: !!field.mask, autoName: false })));
  const [submitted, setSubmitted] = useState(false);
  const focusKey = useRef("");
  const nameInput = useRef<HTMLInputElement>(null);
  useLayoutEffect(() => {
    if (!focusKey.current) return;
    focusKey.current = "";
    nameInput.current?.focus();
  }, [draft]);
  const suggestions = useMemo(() => trackedFieldSuggestions(task), [task]);
  const activityKeys = useMemo(() => (task.activities || []).flatMap(activity => [activity.id, activity.name || ""]).filter(Boolean), [task.activities]);
  const fields = draft.map(({ name, expression, mask }) => ({ name: name.trim(), expression: expression.trim(), ...(mask ? { mask: true } : {}) }));
  const problems = trackedFieldProblems(fields, activityKeys);
  const rowProblem = (index: number) => {
    const row = fields[index];
    if (!row.name && !submitted) return "";  // a new row stays quiet until it is named or saved
    try { parseTrackedReference(row.expression); } catch (error) { return (error as Error).message; }
    return problems.find(problem => problem.startsWith(`${row.name || `Field ${index + 1}`}:`))?.replace(/^[^:]+:\s*/, "") || "";
  };
  const edit = (index: number, change: Partial<(typeof draft)[number]>) => setDraft(rows => rows.map((row, i) => i === index ? { ...row, ...change } : row));
  const add = (name = "", expression = "${input.}", autoName = false) => {
    const key = newStudioId();
    focusKey.current = key;
    setDraft(rows => [...rows, { key, name, expression, mask: false, autoName }]);
  };
  // The Data pane: everything a tracked field may read when the job ends, i.e. the task input,
  // the outputs of every activity that leads to an End, and the task variables.
  const [activeRow, setActiveRow] = useState(-1);
  const [browseNotice, setBrowseNotice] = useState("");
  const { sources, variables } = useMemo(() => {
    if (!project) return { sources: [], variables: [] };
    const visible = (items: any[] = []) => items.filter(item => !item.library_origin || item.library_origin.public);
    const tasks = visible(project.tasks), schemas = visible(project.schemas), resources = visible(project.resources);
    const activities = task.activities || [];
    const ends = activities.filter(activity => activity.type === "end");
    const byId = new Map<string, any>();
    for (const end of ends.length ? ends : activities) {
      for (const source of upstreamActivitySources(end, task, tasks, schemas, resources, false, project.shared_variables || [])) {
        const known = byId.get(source.activity.id);
        if (!known || source.distance < known.distance) byId.set(source.activity.id, source);
      }
    }
    const merged = [...byId.values()].filter(source => !["end", "catch"].includes(source.activity.type)).sort((a, b) => a.distance - b.distance);
    return { sources: merged, variables: activityGroupVariables(undefined, task, tasks, schemas, resources) };
  }, [project, task]);
  const applyBrowsed = (expression: string, index = activeRow) => {
    const picked = trackedFieldBrowsedValue(expression, task.activities || [], draft.filter((_, i) => i !== index).map(row => row.name));
    if ("error" in picked) { setBrowseNotice(picked.error); return; }
    setBrowseNotice("");
    if (index >= 0 && index < draft.length) {
      // A name the user typed is kept; an empty or picked name follows the newest pick.
      setDraft(rows => rows.map((row, i) => i === index ? { ...row, expression: picked.expression,
        ...(!row.name.trim() || row.autoName ? { name: picked.name, autoName: true } : {}) } : row));
    } else if (draft.length < MAX_TRACKED_FIELDS) {
      setActiveRow(draft.length);
      add(picked.name, picked.expression, true);
    }
  };
  const save = () => {
    setSubmitted(true);
    if (readOnly || problems.length) return;
    onSave(fields);
  };
  const title = `Tracked fields · ${task.name}`;
  return <ModalLayer onEscape={onClose}>
    {/* A div, not a form: the Data panel's tree rows are buttons and must not submit the dialog. */}
    <div className="runtime-modal task-variables-dialog tracked-fields-dialog" role="dialog" aria-modal="true" aria-label={title}>
      <header><b className="resource-icon-label"><Tags aria-hidden="true"/>{title}</b>
        <button type="button" aria-label="Close tracked fields" onClick={onClose}>×</button></header>
      <main className="tracked-fields-main">
        {project && !readOnly && <div className="tracked-fields-browser dialog-data-pane">
          <DataSourcePane dataOnly sources={sources} runtimeVariables={variables} properties={[]}
            insertLabel={activeRow >= 0 && activeRow < draft.length ? `Use for ${draft[activeRow].name.trim() || `field ${activeRow + 1}`}` : "Add as tracked field"}
            onInsert={(expression: string) => applyBrowsed(expression)}/>
          {browseNotice && <p className="tracked-field-browse-notice" role="status">{browseNotice}</p>}
        </div>}
        <div className="task-variable-fields tracked-fields-list" onKeyDown={event => {
          const target = event.target as HTMLInputElement;
          if (event.key !== "Enter" || target.tagName !== "INPUT" || target.type === "checkbox" || event.nativeEvent.isComposing) return;
          event.preventDefault(); save();
        }}>
        <fieldset className="task-variable-list" disabled={readOnly}>
          <p className="task-variable-intro">Business keys such as an order number or customer id, recorded for every job of this task in Run,
            Debug, deployments and the exported Python engine. Operators find jobs by these values in the Control Plane Insight hub.</p>
          {project && !readOnly && <p className="tracked-field-help">Pick a value from the Data panel: select a field, then use the button below
            the panel, or drag the field onto a Value reference. Or type a reference:</p>}
          <p className="tracked-field-help">Refer to the task input (<code>{"${input.order.id}"}</code>), a task variable
            (<code>{"${vars.total}"}</code>) or an activity output (<code>{"${activities.Parse.output.records[0].id}"}</code>).
            Values are read when the job ends; a missing value is skipped and never fails the job. Mask sensitive values: only a digest and the last four characters are kept.</p>
          {!draft.length && <p className="tracked-field-empty">No tracked fields yet. Add one, or start from a common key:{" "}
            {presets.map(([name, expression]) => <button key={name} type="button" onClick={() => add(name, expression)}>{name}</button>)}</p>}
          <datalist id={listId}>{suggestions.map(value => <option key={value} value={value}/>)}</datalist>
          {draft.map((row, index) => {
            const problem = rowProblem(index);
            const errorId = `${listId}-error-${index}`;
            return <div className={`task-variable-row tracked-field-row ${index === activeRow ? "tracked-field-active" : ""}`} key={row.key}
              onFocusCapture={() => setActiveRow(index)}>
              <div className="tracked-field-line">
                <label>Name<input ref={row.key === focusKey.current ? nameInput : undefined} value={row.name} maxLength={64}
                  placeholder="orderNumber" spellCheck={false} aria-invalid={!!problem} aria-describedby={problem ? errorId : undefined}
                  onChange={event => edit(index, { name: event.target.value, autoName: false })}/></label>
                <label>Value reference<input value={row.expression}
                  onDragOver={event => { if (event.dataTransfer.types.includes("expression")) { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; } }}
                  onDrop={event => { const dropped = event.dataTransfer.getData("expression"); if (!dropped) return; event.preventDefault(); setActiveRow(index); applyBrowsed(dropped, index); }} list={listId} maxLength={500} spellCheck={false}
                  placeholder="${input.order.id}" aria-invalid={!!problem} aria-describedby={problem ? errorId : undefined}
                  onChange={event => edit(index, { expression: event.target.value })}/></label>
                <label className="tracked-field-mask" title="Keep only a SHA-256 digest and the last four characters">
                  <input type="checkbox" checked={row.mask} onChange={event => edit(index, { mask: event.target.checked })}/>Mask value</label>
                <button type="button" className="task-variable-remove" title="Remove tracked field"
                  aria-label={row.name ? `Remove tracked field ${row.name}` : "Remove tracked field"}
                  onClick={() => { setActiveRow(-1); setDraft(rows => rows.filter((_, i) => i !== index)); }}><Trash2 aria-hidden="true"/></button>
              </div>
              {problem && <p className="tracked-field-error" id={errorId}>{problem}</p>}
            </div>;
          })}
        </fieldset>
        </div>
      </main>
      <footer>
        {submitted && problems.length > 0 && <span role="alert">{problems.slice(0, 5).join(" ")}</span>}
        {!readOnly && <button type="button" className="task-variable-add" onClick={() => add()} disabled={draft.length >= MAX_TRACKED_FIELDS}>
          <Plus aria-hidden="true"/> Add tracked field</button>}
        <div className="task-variable-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" type="button" onClick={save} disabled={readOnly}>Save tracked fields</button>
        </div>
      </footer>
    </div>
  </ModalLayer>;
}
