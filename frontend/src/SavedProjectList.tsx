import { useState } from "react";
import { Copy, Lock } from "lucide-react";
import { changedLabel, copyName, listedProjects, type SavedProject, type SavedProjectOrder } from "./savedProjects";

const ORDER = "mina-saved-projects-order";

export default function SavedProjectList({ projects, busy, icon, onOpen, onCopied, onError }: {
  projects: SavedProject[]; busy: boolean; icon: React.ReactNode;
  onOpen: (id: string) => void; onCopied: () => Promise<void>; onError: (message: string) => void;
}) {
  const [filter, setFilter] = useState("");
  const [order, setOrder] = useState<SavedProjectOrder>(() => localStorage.getItem(ORDER) === "name" ? "name" : "changed");
  const [copying, setCopying] = useState<{ id: string; name: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const shown = listedProjects(projects, filter, order);
  // Several saved projects can share a name (samples opened twice); show a short id so they can be told apart.
  const repeated = new Set(projects.map(item => item.name).filter((name, index, names) => names.indexOf(name) !== index));
  const copy = async () => {
    if (!copying || saving) return;
    setSaving(true); onError(""); setMessage("");
    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(copying.id)}/copy`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ name: copying.name }) });
      const saved = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof saved?.detail === "string" ? saved.detail : `The project could not be copied (HTTP ${response.status}).`);
      setCopying(null);
      setMessage(`Copied to “${saved.name}”.`);
      await onCopied();
    } catch (problem) { onError(problem instanceof Error ? problem.message : String(problem)); }
    finally { setSaving(false); }
  };
  return <>
    <div className="saved-projects-tools">
      <label>Find a project<input value={filter} onChange={event => setFilter(event.target.value)} autoFocus/></label>
      <label>Sort by<select value={order} onChange={event => {
        const next = event.target.value as SavedProjectOrder;
        setOrder(next); localStorage.setItem(ORDER, next);
      }}><option value="changed">Last changed</option><option value="name">Name</option></select></label>
    </div>
    {message && <p role="status">{message}</p>}
    {!shown.length && <p>{projects.length ? "No matching saved projects." : "No saved projects yet."}</p>}
    <div className="saved-workspace-projects">{shown.map(item => {
      const changed = changedLabel(item.changedAt);
      return <div key={item.id} className="saved-project-row">
        <button type="button" disabled={busy} onClick={() => onOpen(item.id)} title={`${item.name} (${item.id})`}>
          {icon}<span>{item.name}{repeated.has(item.name) && <em className="saved-project-id"> · {item.id.slice(-8)}</em>}
            <small>{[changed && `Changed ${changed}`, item.tasks !== undefined && `${item.tasks} task${item.tasks === 1 ? "" : "s"}`].filter(Boolean).join(" · ")}</small>
            {item.openedBy && <small className="saved-project-locked"><Lock aria-hidden="true"/> Open by {item.openedBy}{item.openedAt && ` since ${changedLabel(item.openedAt)}`}</small>}</span>
          <small>{item.environment}</small>
        </button>
        <button type="button" className="saved-project-copy" disabled={busy || saving} aria-label={`Copy ${item.name}`} title="Save a copy under a new name"
          onClick={() => { onError(""); setMessage(""); setCopying(copying?.id === item.id ? null : { id: item.id, name: copyName(item.name, projects) }); }}><Copy aria-hidden="true"/></button>
        {copying?.id === item.id && <form onSubmit={event => { event.preventDefault(); void copy(); }}>
          <label>Name of the copy<input value={copying.name} maxLength={120} autoFocus onFocus={event => event.target.select()} onChange={event => setCopying({ id: item.id, name: event.target.value })}/></label>
          <button type="submit" disabled={saving || !copying.name.trim()}>{saving ? "Copying…" : "Create copy"}</button>
          <button type="button" onClick={() => setCopying(null)}>Cancel</button>
        </form>}
      </div>;
    })}</div>
  </>;
}
