import { useEffect, useMemo, useState } from "react";
import { History, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { collapseDiff, diffProjects, lineDiff, prettyJson, type VersionChange, type VersionProject } from "./projectVersions";
import "./project-versions.css";

type VersionSummary = { id: string; savedAt: string; label: string; checkpoint: boolean;
  summary: { name: string; tasks: number; activities: number; connections: number; schemas: number } };
type VersionDetail = VersionSummary & { project: VersionProject };

const changeLabel: Record<VersionChange["change"], string> = { added: "Added since", removed: "Removed since", changed: "Changed since" };

async function readJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { cache: "no-store", ...init });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Version history is unavailable.");
  return body as T;
}

function DiffView({ change }: { change: VersionChange }) {
  const lines = useMemo(() => collapseDiff(lineDiff(prettyJson(change.before), prettyJson(change.after))), [change]);
  return <pre className="project-versions-diff" aria-label={`Differences in ${change.name}`}>{lines.map((line, index) => line.type === "skip"
    ? <span key={index} className="skip">… {line.count} unchanged line{line.count === 1 ? "" : "s"}</span>
    : <span key={index} className={line.type}>{line.type === "add" ? "+ " : line.type === "remove" ? "- " : "  "}{line.text}</span>)}</pre>;
}

export default function ProjectVersionsDialog({ projectId, current, dirty, readOnly, normalize = value => value, onRestore, onClose }: {
  projectId: string; current: VersionProject; dirty: boolean; readOnly: boolean; normalize?: (project: VersionProject) => VersionProject;
  onRestore: (project: VersionProject, version: VersionSummary) => void; onClose: () => void;
}) {
  const base = `/api/projects/${encodeURIComponent(projectId)}/versions`;
  const [versions, setVersions] = useState<VersionSummary[]>();
  const [limit, setLimit] = useState(50);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<VersionDetail>();
  const [open, setOpen] = useState("");
  const [error, setError] = useState("");
  const [checkpoint, setCheckpoint] = useState("");
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    readJson<{ versions: VersionSummary[]; limit: number }>(base, { signal: controller.signal })
      .then(result => { setVersions(result.versions); setLimit(result.limit); })
      .catch(problem => { if (!controller.signal.aborted) setError(problem.message); });
    return () => controller.abort();
  }, [base, revision]);
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    setDetail(undefined); setOpen("");
    readJson<VersionDetail>(`${base}/${encodeURIComponent(selected)}`, { signal: controller.signal }).then(setDetail)
      .catch(problem => { if (!controller.signal.aborted) setError(problem.message); });
    return () => controller.abort();
  }, [base, selected]);

  const restored = useMemo(() => detail ? normalize(detail.project) : undefined, [detail, normalize]);
  const changes = useMemo(() => restored ? diffProjects(restored, current) : [], [restored, current]);
  const saveCheckpoint = async () => {
    setBusy(true); setError("");
    try {
      await readJson(base, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ label: checkpoint.trim() }) });
      setCheckpoint(""); setRevision(value => value + 1);
    } catch (problem) { setError(problem instanceof Error ? problem.message : String(problem)); }
    finally { setBusy(false); }
  };
  const restore = () => {
    if (!detail) return;
    if (!confirm(`Load the version saved ${new Date(detail.savedAt).toLocaleString()} into the editor? ${changes.length} change${changes.length === 1 ? "" : "s"} will be reverted. Undo (Ctrl+Z) returns to the current project; Studio saves the restored version like any edit.`)) return;
    onRestore(restored!, detail);
  };

  return <ModalLayer onEscape={onClose} onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="project-versions" role="dialog" aria-modal="true" aria-labelledby="project-versions-title">
      <header><h2 id="project-versions-title"><History aria-hidden="true"/>Version History</h2>
        <button type="button" aria-label="Close version history" onClick={onClose}><X aria-hidden="true"/></button></header>
      <main>
        <aside aria-label="Saved versions">
          <form className="project-versions-checkpoint" onSubmit={event => { event.preventDefault(); if (checkpoint.trim()) void saveCheckpoint(); }}>
            <label>Name the saved project<input value={checkpoint} maxLength={120} placeholder="e.g. Before mapping refactor" onChange={event => setCheckpoint(event.target.value)}/></label>
            <button type="submit" disabled={busy || !checkpoint.trim()}>Save checkpoint</button>
            {dirty && <small>Unsaved edits are not part of a checkpoint. Save first to include them.</small>}
          </form>
          {!versions ? <p>{error ? "" : "Loading versions…"}</p> : !versions.length ? <p>No versions yet. A version is recorded each time the project is saved.</p> :
            versions.map(version => <button type="button" key={version.id} className="project-versions-entry" aria-pressed={selected === version.id}
              onClick={() => setSelected(version.id)}>
              <strong>{version.label || new Date(version.savedAt).toLocaleString()}</strong>
              {version.label && <small>{new Date(version.savedAt).toLocaleString()}</small>}
              <small>{version.checkpoint ? "Checkpoint · " : ""}{version.summary.tasks} tasks · {version.summary.activities} activities · {version.summary.connections} connections</small>
            </button>)}
          {versions && <small>Keeps the latest {limit} versions. Saves within a minute of each other are combined; checkpoints are kept as named.</small>}
        </aside>
        <article aria-label="Changes since the selected version">
          {error && <p role="alert">{error}</p>}
          {!selected ? <p>Select a version to see what changed since it was saved.</p> : !detail ? <p>Loading version…</p> : <>
            <h3>{changes.length ? `${changes.length} change${changes.length === 1 ? "" : "s"} since this version` : "This version matches the current project."}</h3>
            <ul className="project-versions-changes">{changes.map(change => <li key={change.key}>
              <button type="button" aria-expanded={open === change.key} onClick={() => setOpen(value => value === change.key ? "" : change.key)}>
                <strong>{change.name}</strong><small>{changeLabel[change.change]} · {change.kind} · {change.where}</small>
              </button>
              {open === change.key && <DiffView change={change}/>}
            </li>)}</ul>
          </>}
        </article>
      </main>
      <footer>
        {readOnly && <small>Stop Run and Debug to restore a version.</small>}
        <button type="button" onClick={onClose}>Close</button>
        <button type="button" className="primary" disabled={!detail || !changes.length || readOnly} onClick={restore}>Restore this version</button>
      </footer>
    </section>
  </ModalLayer>;
}
