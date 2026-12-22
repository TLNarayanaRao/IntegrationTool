import { useState } from "react";
import { Puzzle, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { deleteSnippet, loadSnippets, saveSnippet, type ActivitySnippet } from "./activitySnippets";
import "./project-versions.css";

export default function SnippetsDialog({ selection, canInsert, taskName, onInsert, onClose }: {
  selection: Pick<ActivitySnippet, "activities" | "transitions" | "groups"> | null;
  canInsert: string; taskName: string;
  onInsert: (snippet: ActivitySnippet) => void; onClose: () => void;
}) {
  const [snippets, setSnippets] = useState(() => loadSnippets());
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const save = () => {
    setError(""); setMessage("");
    try {
      const saved = saveSnippet(name, description, selection!);
      setSnippets(loadSnippets()); setName(""); setDescription("");
      setMessage(`Saved “${saved.name}” with ${saved.activities.length} activit${saved.activities.length === 1 ? "y" : "ies"}.`);
    } catch (problem) { setError(problem instanceof Error ? problem.message : String(problem)); }
  };
  const remove = (snippet: ActivitySnippet) => {
    if (!confirm(`Delete the snippet “${snippet.name}”? This cannot be undone.`)) return;
    try { deleteSnippet(snippet.id); setSnippets(loadSnippets()); } catch (problem) { setError(problem instanceof Error ? problem.message : String(problem)); }
  };
  return <ModalLayer onEscape={onClose} onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="project-versions activity-snippets" role="dialog" aria-modal="true" aria-labelledby="activity-snippets-title">
      <header><h2 id="activity-snippets-title"><Puzzle aria-hidden="true"/>Activity Snippets</h2>
        <button type="button" aria-label="Close activity snippets" onClick={onClose}><X aria-hidden="true"/></button></header>
      <main>
        <aside aria-label="Save selection">
          <form className="project-versions-checkpoint" onSubmit={event => { event.preventDefault(); save(); }}>
            <strong>Save selection as snippet</strong>
            <small>{selection ? `${selection.activities.length} selected activit${selection.activities.length === 1 ? "y" : "ies"}, ${selection.transitions.length} internal transition${selection.transitions.length === 1 ? "" : "s"}${selection.groups.length ? `, ${selection.groups.length} group${selection.groups.length === 1 ? "" : "s"}` : ""}`
              : "Select activities on the canvas (Ctrl/Shift-click) to save them."}</small>
            <label>Name<input value={name} maxLength={120} disabled={!selection} onChange={event => setName(event.target.value)} placeholder="e.g. Validate and log order"/></label>
            <label>Description<input value={description} maxLength={500} disabled={!selection} onChange={event => setDescription(event.target.value)}/></label>
            <button type="submit" disabled={!selection || !name.trim()}>Save snippet</button>
            <small>Snippets are stored for this Studio user. A snippet with the same name is replaced. Connections and properties are referenced, not copied.</small>
          </form>
          {error && <p role="alert">{error}</p>}
          {message && <p role="status">{message}</p>}
        </aside>
        <article aria-label="Saved snippets">
          <h3>Saved snippets ({snippets.length})</h3>
          {canInsert && <p>{canInsert}</p>}
          {!snippets.length ? <p>No snippets yet.</p> : <ul className="project-versions-changes">{snippets.map(snippet => <li key={snippet.id}>
            <div className="activity-snippet-row">
              <span><strong>{snippet.name}</strong>
                <small>{snippet.activities.length} activit{snippet.activities.length === 1 ? "y" : "ies"} · {snippet.activities.map(item => item.name).slice(0, 4).join(", ")}{snippet.activities.length > 4 ? "…" : ""}</small>
                {snippet.description && <small>{snippet.description}</small>}
                <small>Saved {new Date(snippet.createdAt).toLocaleString()}</small></span>
              <button type="button" disabled={!!canInsert} onClick={() => { onInsert(snippet); onClose(); }}>Insert into {taskName}</button>
              <button type="button" aria-label={`Delete snippet ${snippet.name}`} onClick={() => remove(snippet)}>Delete</button>
            </div>
          </li>)}</ul>}
        </article>
      </main>
      <footer><button type="button" onClick={onClose}>Close</button></footer>
    </section>
  </ModalLayer>;
}
