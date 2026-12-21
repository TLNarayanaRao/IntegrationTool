import { useDeferredValue, useMemo, useState } from "react";
import { planPropertyRename, planVariableRename, type RefactorLocation, type RefactorProject, type VariableTarget } from "./studioRefactor";

export type RenameRequest = { kind: "property"; key: string } | VariableTarget;
const PREVIEW_LIMIT = 300;

/** Rename with a preview of every change. Nothing changes until Apply, and
 * Apply is one Studio change, so Undo (Ctrl+Z) restores everything at once. */
export default function RefactorRenamePanel({ project, request, onApply, onCancel, onOpen }: {
  project: RefactorProject;
  request: RenameRequest;
  onApply: (apply: (project: any) => any, summary: string) => void;
  onCancel: () => void;
  onOpen: (location: RefactorLocation) => void;
}) {
  const from = request.kind === "property" ? request.key : request.id;
  const [name, setName] = useState(from);
  const pending = useDeferredValue(name);
  const plan = useMemo(() => request.kind === "property"
    ? planPropertyRename(project, request.key, pending)
    : planVariableRename(project, request, pending), [project, request, pending]);
  const unchanged = pending.trim() === from;
  const label = request.kind === "property" ? "property" : "task variable";
  // While the preview catches up with typing, Apply re-checks the typed name itself.
  const ready = pending === name ? !!plan.project : true;
  const apply = () => {
    const to = name.trim();
    const current = pending === name ? plan : request.kind === "property"
      ? planPropertyRename(project, request.key, to) : planVariableRename(project, request, to);
    if (!current.project) return;
    const references = current.changes.length;
    // Re-plan against the latest project so edits made meanwhile are never lost.
    onApply(current => (request.kind === "property" ? planPropertyRename(current, request.key, to)
      : planVariableRename(current, request, to)).project ?? current,
    `Renamed ${label} ${from} to ${to} · ${references} change${references === 1 ? "" : "s"} · Undo (Ctrl+Z) restores the previous names.`);
  };
  return <form className="refactor-rename" aria-labelledby="refactor-rename-title" onSubmit={event => { event.preventDefault(); apply(); }}>
    <h3 id="refactor-rename-title">Rename {label} <code>{from}</code>{request.kind === "variable" ? null : <small> in every environment</small>}</h3>
    <label>New name<input autoFocus value={name} spellCheck={false} aria-describedby="refactor-rename-status"
      aria-invalid={!unchanged && !!plan.error} onChange={event => setName(event.target.value)}/></label>
    <p id="refactor-rename-status" role="status" className={!unchanged && plan.error ? "refactor-error" : undefined}>
      {unchanged ? `Type a new name to preview every ${request.kind === "property" ? "environment and reference" : "reference in this task"} that changes.`
        : plan.error || `${plan.changes.length} change${plan.changes.length === 1 ? "" : "s"} will be made. Review them, then Apply.`}
    </p>
    {plan.warnings.length > 0 && <ul className="refactor-warnings" aria-label="Warnings">{plan.warnings.map(item => <li key={item}>{item}</li>)}</ul>}
    {!unchanged && plan.changes.length > 0 && <div className="refactor-preview" tabIndex={0} aria-label="Changes preview">
      <ol>{plan.changes.slice(0, PREVIEW_LIMIT).map(change => <li key={change.key}>
        <button type="button" className="refactor-open" onClick={() => onOpen(change.location)} title="Open this location"
          aria-label={`Open ${change.where} · ${change.field}`}><strong>{change.where}</strong><small>{change.field}</small></button>
        <div className="refactor-diff"><del aria-label="Before">{change.before}</del><ins aria-label="After">{change.after}</ins></div>
      </li>)}</ol>
      {plan.changes.length > PREVIEW_LIMIT && <p>… and {plan.changes.length - PREVIEW_LIMIT} more.</p>}
    </div>}
    <div className="refactor-actions">
      <button type="button" onClick={onCancel}>Back</button>
      <button type="submit" className="primary" disabled={!ready}>Apply rename</button>
    </div>
  </form>;
}
