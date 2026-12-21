import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Plus, Tags, Trash2 } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { newStudioId } from "./studioObjectName";
import { MAX_TRACKED_FIELDS, parseTrackedReference, trackedFieldProblems, trackedFieldSuggestions, type TrackedField } from "./trackedFields";
import "./task-variables.css";
import "./tracked-fields.css";

type TaskShape = {
  id: string; name: string;
  activities?: { id: string; name?: string; type?: string }[];
  task_variables?: { name: string }[];
  tracked_fields?: TrackedField[];
};

const presets: [string, string][] = [["orderNumber", "${input.orderNumber}"], ["customerId", "${input.customerId}"], ["invoiceNumber", "${input.invoiceNumber}"]];

/** Business keys recorded for every job of a task and searchable in the Control Plane Insight hub. */
export default function TrackedFieldsDialog({ task, readOnly, onSave, onClose }: {
  task: TaskShape; readOnly?: boolean; onSave: (fields: TrackedField[]) => void; onClose: () => void;
}) {
  const listId = useId();
  const [draft, setDraft] = useState(() => (task.tracked_fields || []).map(field => ({ key: newStudioId(), ...field, mask: !!field.mask })));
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
  const add = (name = "", expression = "${input.}") => {
    const key = newStudioId();
    focusKey.current = key;
    setDraft(rows => [...rows, { key, name, expression, mask: false }]);
  };
  const save = () => {
    setSubmitted(true);
    if (readOnly || problems.length) return;
    onSave(fields);
  };
  const title = `Tracked fields · ${task.name}`;
  return <ModalLayer onEscape={onClose}>
    <form className="runtime-modal task-variables-dialog tracked-fields-dialog" role="dialog" aria-modal="true" aria-label={title}
      onSubmit={event => { event.preventDefault(); save(); }}>
      <header><b className="resource-icon-label"><Tags aria-hidden="true"/>{title}</b>
        <button type="button" aria-label="Close tracked fields" onClick={onClose}>×</button></header>
      <main className="task-variable-fields">
        <fieldset className="task-variable-list" disabled={readOnly}>
          <p className="task-variable-intro">Business keys such as an order number or customer id, recorded for every job of this task in Run,
            Debug, deployments and the exported Python engine. Operators find jobs by these values in the Control Plane Insight hub.</p>
          <p className="tracked-field-help">Refer to the task input (<code>{"${input.order.id}"}</code>), a task variable
            (<code>{"${vars.total}"}</code>) or an activity output (<code>{"${activities.Parse.output.records[0].id}"}</code>).
            Values are read when the job ends; a missing value is skipped and never fails the job. Mask sensitive values: only a digest and the last four characters are kept.</p>
          {!draft.length && <p className="tracked-field-empty">No tracked fields yet. Add one, or start from a common key:{" "}
            {presets.map(([name, expression]) => <button key={name} type="button" onClick={() => add(name, expression)}>{name}</button>)}</p>}
          <datalist id={listId}>{suggestions.map(value => <option key={value} value={value}/>)}</datalist>
          {draft.map((row, index) => {
            const problem = rowProblem(index);
            const errorId = `${listId}-error-${index}`;
            return <div className="task-variable-row tracked-field-row" key={row.key}>
              <div className="tracked-field-line">
                <label>Name<input ref={row.key === focusKey.current ? nameInput : undefined} value={row.name} maxLength={64}
                  placeholder="orderNumber" spellCheck={false} aria-invalid={!!problem} aria-describedby={problem ? errorId : undefined}
                  onChange={event => edit(index, { name: event.target.value })}/></label>
                <label>Value reference<input value={row.expression} list={listId} maxLength={500} spellCheck={false}
                  placeholder="${input.order.id}" aria-invalid={!!problem} aria-describedby={problem ? errorId : undefined}
                  onChange={event => edit(index, { expression: event.target.value })}/></label>
                <label className="tracked-field-mask" title="Keep only a SHA-256 digest and the last four characters">
                  <input type="checkbox" checked={row.mask} onChange={event => edit(index, { mask: event.target.checked })}/>Mask value</label>
                <button type="button" className="task-variable-remove" title="Remove tracked field"
                  aria-label={row.name ? `Remove tracked field ${row.name}` : "Remove tracked field"}
                  onClick={() => setDraft(rows => rows.filter((_, i) => i !== index))}><Trash2 aria-hidden="true"/></button>
              </div>
              {problem && <p className="tracked-field-error" id={errorId}>{problem}</p>}
            </div>;
          })}
        </fieldset>
      </main>
      <footer>
        {submitted && problems.length > 0 && <span role="alert">{problems.slice(0, 5).join(" ")}</span>}
        {!readOnly && <button type="button" className="task-variable-add" onClick={() => add()} disabled={draft.length >= MAX_TRACKED_FIELDS}>
          <Plus aria-hidden="true"/> Add tracked field</button>}
        <div className="task-variable-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" type="submit" disabled={readOnly}>Save tracked fields</button>
        </div>
      </footer>
    </form>
  </ModalLayer>;
}
