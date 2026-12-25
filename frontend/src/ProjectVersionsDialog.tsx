import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, History, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { collapseDiff, diffProjects, lineDiff, prettyJson, restoreTask, type VersionChange, type VersionProject } from "./projectVersions";
import { buildVersionTree, countChanges, versionHeadline, type TreeChange, type VersionNode } from "./versionTree";
import "./project-versions.css";

type VersionSummary = { id: string; savedAt: string; label: string; checkpoint: boolean; saved?: boolean;
  summary: { name: string; tasks: number; activities: number; connections: number; schemas: number } };
type VersionDetail = VersionSummary & { project: VersionProject };

const changeLabel: Record<TreeChange, string> = { added: "Added", removed: "Removed", changed: "Changed", renamed: "Renamed" };
const PAGE = 50;
const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? "" : "s"}`;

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

function TreeNode({ node, restorable, onRestoreTask }: { node: VersionNode; restorable?: Set<string>; onRestoreTask?: (key: string, name: string) => void }) {
  // Everything opens at first except the activities of a task that was added or removed as a whole.
  const [open, setOpen] = useState(!(node.source?.kind === "Task" && node.children.length > 0 && node.change !== "changed"));
  const [details, setDetails] = useState(false);
  const expandable = node.children.length > 0 || node.actions.length > 0;
  const heading = <><strong>{node.label}</strong>{node.detail && node.detail !== node.label && <small>{node.detail}</small>}
    {node.change && <em data-change={node.change}>{changeLabel[node.change]}</em>}</>;
  return <li>
    <div className="version-tree-row">
      {expandable ? <button type="button" className="version-tree-toggle" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        {open ? <ChevronDown aria-hidden="true"/> : <ChevronRight aria-hidden="true"/>}{heading}</button>
        : <span className="version-tree-toggle">{heading}</span>}
      {node.source && node.source.change === "changed" && <button type="button" className="version-tree-details" aria-expanded={details}
        aria-label={`${details ? "Hide" : "Show"} the exact differences in ${node.label}`} onClick={() => setDetails(value => !value)}>{details ? "Hide details" : "Details"}</button>}
      {onRestoreTask && restorable?.has(node.key) && <button type="button" className="version-tree-details" aria-label={`Restore only the task ${node.label}`}
        title="Bring back this task as it was saved. The rest of the project stays as it is." onClick={() => onRestoreTask(node.key, node.label)}>Restore task</button>}
    </div>
    {details && node.source && <DiffView change={node.source}/>}
    {open && expandable && <ul>
      {node.actions.map((action, index) => <li key={`action:${index}`} className="version-tree-action">{action}</li>)}
      {node.children.map(child => <TreeNode key={child.key} node={child} restorable={restorable} onRestoreTask={onRestoreTask}/>)}
    </ul>}
  </li>;
}

export default function ProjectVersionsDialog({ projectId, current, dirty, readOnly, normalize = value => value, activityLabel, onRestore, onClose }: {
  projectId: string; current: VersionProject; dirty: boolean; readOnly: boolean; normalize?: (project: VersionProject) => VersionProject;
  activityLabel?: (activity: { type: string; config: Record<string, unknown> }) => string;
  onRestore: (project: VersionProject, version: VersionSummary, taskName?: string) => void; onClose: () => void;
}) {
  const base = `/api/projects/${encodeURIComponent(projectId)}/versions`;
  const [versions, setVersions] = useState<VersionSummary[]>();
  const [limit, setLimit] = useState(50);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<VersionDetail>();
  // The version saved just before the selected one; null when the selected version is the oldest kept.
  const [earlier, setEarlier] = useState<VersionDetail | null>();
  const [view, setView] = useState<"save" | "now">("save");
  const [headlines, setHeadlines] = useState<Record<string, string>>({});
  const latestTools = useRef({ normalize, activityLabel });
  latestTools.current = { normalize, activityLabel };
  const [error, setError] = useState("");
  const [checkpoint, setCheckpoint] = useState("");
  const [revision, setRevision] = useState(0);
  const [filter, setFilter] = useState("");
  const [savedOnly, setSavedOnly] = useState(false);
  const [pages, setPages] = useState(1);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    readJson<{ versions: VersionSummary[]; limit: number }>(base, { signal: controller.signal })
      .then(result => { setVersions(result.versions); setLimit(result.limit); setSelected(value => result.versions.some(item => item.id === value) ? value : result.versions[0]?.id || ""); })
      .catch(problem => { if (!controller.signal.aborted) setError(problem.message); });
    return () => controller.abort();
  }, [base, revision]);
  useEffect(() => {
    if (!selected || !versions) return;
    const controller = new AbortController(), index = versions.findIndex(item => item.id === selected), previous = versions[index + 1];
    const load = (id: string) => readJson<VersionDetail>(`${base}/${encodeURIComponent(id)}`, { signal: controller.signal });
    setDetail(undefined); setEarlier(undefined);
    Promise.all([load(selected), previous ? load(previous.id) : null])
      .then(([version, before]) => { if (!controller.signal.aborted) { setDetail(version); setEarlier(before); } })
      .catch(problem => { if (!controller.signal.aborted) setError(problem.message); });
    return () => controller.abort();
  }, [base, selected, versions]);
  // Older versions are named when they are listed; a search needs the names of all of them.
  const named = versions ? filter.trim() ? versions.length : Math.min(versions.length, pages * PAGE) : 0;
  const known = useRef({ versions, headlines });
  known.current.headlines = headlines;
  // Name what each save changed in the list, newest first. At most two versions are held at a time.
  useEffect(() => {
    if (!versions) return;
    const controller = new AbortController();
    // Names found for this list are kept when more of it is shown.
    const done = known.current.versions === versions ? known.current.headlines : {};
    known.current.versions = versions;
    void (async () => {
      const load = async (id: string) => latestTools.current.normalize((await readJson<VersionDetail>(`${base}/${encodeURIComponent(id)}`, { signal: controller.signal })).project);
      try {
        let after: VersionProject | undefined;
        for (let index = 0; index < Math.min(named, versions.length - 1); index++) {
          if (done[versions[index].id]) { after = undefined; continue; }
          after ??= await load(versions[index].id);
          const before = await load(versions[index + 1].id);
          if (controller.signal.aborted) return;
          const text = versionHeadline(buildVersionTree(diffProjects(before, after), latestTools.current.activityLabel));
          setHeadlines(value => ({ ...value, [versions[index].id]: text }));
          after = before;
        }
      } catch { /* The list still works without these lines; selecting a version reports the problem. */ }
    })();
    return () => controller.abort();
  }, [base, versions, named]);

  const restored = useMemo(() => detail ? normalize(detail.project) : undefined, [detail, normalize]);
  const changes = useMemo(() => restored ? diffProjects(restored, current) : [], [restored, current]);
  const tree = useMemo(() => {
    const rows = view === "now" ? changes : restored && earlier ? diffProjects(normalize(earlier.project), restored) : [];
    return buildVersionTree(rows, latestTools.current.activityLabel);
  }, [view, changes, restored, earlier, normalize]);
  const total = countChanges(tree);
  // Tasks that the selected version has and that differ from the open project.
  const restorable = useMemo(() => new Set(buildVersionTree(changes).filter(node => node.key === "tasks")
    .flatMap(node => node.children).filter(node => node.change !== "added").map(node => node.key)), [changes]);
  const words = filter.trim().toLowerCase();
  const matching = (versions || []).filter(version => (!savedOnly || version.checkpoint || version.saved)
    && (!words || [version.label, new Date(version.savedAt).toLocaleString(), headlines[version.id]].some(text => text?.toLowerCase().includes(words))));
  const listed = matching.slice(0, pages * PAGE);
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

  const restoreOne = (key: string, name: string) => {
    if (!detail || !restored) return;
    if (!confirm(`Bring back only the task ${name} as it was saved ${new Date(detail.savedAt).toLocaleString()}? The rest of the project stays as it is. Undo (Ctrl+Z) returns to the current task.`)) return;
    onRestore(restoreTask(current, restored, key.slice("task:".length)), detail, name);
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
          {!!versions?.length && <div className="project-versions-filter">
            <input type="search" value={filter} aria-label="Find a version" placeholder="Find a task, name or date" onChange={event => { setFilter(event.target.value); setPages(1); }}/>
            <label><input type="checkbox" checked={savedOnly} onChange={event => { setSavedOnly(event.target.checked); setPages(1); }}/>Only versions I saved</label>
          </div>}
          {!versions ? <p>{error ? "" : "Loading versions…"}</p> : !versions.length ? <p>No versions yet. A version is recorded each time the project is saved.</p> :
            listed.map(version => <button type="button" key={version.id} className="project-versions-entry" aria-pressed={selected === version.id}
              onClick={() => setSelected(version.id)}>
              <strong>{version.label || new Date(version.savedAt).toLocaleString()}</strong>
              {version.label && <small>{new Date(version.savedAt).toLocaleString()}</small>}
              {headlines[version.id] && <span className="project-versions-headline">{headlines[version.id]}</span>}
              <small>{version.checkpoint ? "Checkpoint · " : version.saved ? "Saved · " : ""}{plural(version.summary.tasks, "task")} · {version.summary.activities} {version.summary.activities === 1 ? "activity" : "activities"} · {plural(version.summary.connections, "connection")}</small>
            </button>)}
          {!!versions?.length && !listed.length && <p>{words && Object.keys(headlines).length < versions.length - 1 ? "Searching older versions…" : "No version matches."}</p>}
          {matching.length > listed.length && <button type="button" onClick={() => setPages(value => value + 1)}>Show {Math.min(PAGE, matching.length - listed.length)} older versions</button>}
          {versions && <small>Keeps the latest {limit} versions. Each time you save, that version is kept. Automatic saves made within 30 seconds are combined.</small>}
        </aside>
        <article aria-label="Changes in the selected version">
          {error && <p role="alert">{error}</p>}
          {!selected ? versions?.length ? <p>Select a version to see what changed.</p> : null : !detail || earlier === undefined ? !error && <p>Loading version…</p> : <>
            <div className="project-versions-view" role="group" aria-label="What to compare">
              <button type="button" aria-pressed={view === "save"} onClick={() => setView("save")}>Changed in this version</button>
              <button type="button" aria-pressed={view === "now"} onClick={() => setView("now")}>Changed since, until now</button>
            </div>
            <h3>{view === "save" && !earlier ? "This is the oldest version kept, so there is no earlier version to compare it with."
              : total ? `${plural(total, "change")} ${view === "save" ? "in this version" : "since this version"}`
                : view === "save" ? "Nothing changed in this version." : "This version matches the current project."}</h3>
            <ul className="version-tree" key={`${detail.id}:${view}`}>{tree.map(node => <TreeNode key={node.key} node={node} restorable={restorable} onRestoreTask={readOnly ? undefined : restoreOne}/>)}</ul>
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
