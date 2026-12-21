import { useDeferredValue, useMemo, useState } from "react";
import { Search, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { packagePaths, type PackageCatalog } from "./ProjectPackages";
import {
  projectReferences, projectSearchIndex, projectSearchKinds, searchProject,
  type ProjectSearchRow, type ReferenceTarget, type SearchLocation, type SearchProject,
} from "./projectSearch";
import {
  searchProjectContent, variableSearchRows, variableUsages,
  type RefactorLocation, type RefactorProject, type VariableTarget,
} from "./studioRefactor";
import RefactorRenamePanel, { type RenameRequest } from "./RefactorRenamePanel";
import "./project-search.css";
import "./studio-refactor.css";

const RESULT_LIMIT = 100;
type Target = ReferenceTarget | VariableTarget;
type Row = { key: string; name: string; kind: string; detail: string; location: RefactorLocation; target?: Target; snippet?: string };
const sameTarget = (a?: Target, b?: Target) => !!a && !!b && a.kind === b.kind && a.id === b.id &&
  (!("taskId" in a) || ("taskId" in b && a.taskId === b.taskId));
const renameRequest = (target?: Target): RenameRequest | null => target?.kind === "property" ? { kind: "property", key: target.id }
  : target?.kind === "variable" ? target : null;

function Highlight({ text, query, matchCase }: { text: string; query: string; matchCase: boolean }) {
  const index = (matchCase ? text : text.toLowerCase()).indexOf(matchCase ? query : query.toLowerCase());
  if (!query || index < 0) return <>{text}</>;
  return <>{text.slice(0, index)}<mark>{text.slice(index, index + query.length)}</mark>{text.slice(index + query.length)}</>;
}

export default function ProjectSearch({ project, initialTarget, initialMode, onOpen, onOpenTaskVariables, onRefactor, onClose }: {
  project: SearchProject & { object_packages?: PackageCatalog };
  initialTarget?: ReferenceTarget;
  initialMode?: "names" | "content";
  onOpen: (location: SearchLocation) => void;
  onOpenTaskVariables?: (taskId: string) => void;
  onRefactor?: (apply: (project: any) => any, summary: string) => void;
  onClose: () => void;
}) {
  const refactorProject = project as unknown as RefactorProject;
  const [target, setTarget] = useState<Target | undefined>(initialTarget);
  const [mode, setMode] = useState<"names" | "content">(initialMode ?? "names");
  const [rename, setRename] = useState<RenameRequest | null>(null);
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  const [matchCase, setMatchCase] = useState(false);
  const deferredQuery = useDeferredValue(query);
  const rows = useMemo<Row[]>(() => [...projectSearchIndex(project, {
    tasks: packagePaths(project.object_packages?.tasks, project.tasks.filter(item => !item.library_origin)),
    resources: packagePaths(project.object_packages?.resources, project.resources.filter(item => !item.library_origin)),
    schemas: packagePaths(project.object_packages?.schemas, project.schemas.filter(item => !item.library_origin)),
  }), ...variableSearchRows(refactorProject)], [project, refactorProject]);
  const references = useMemo<Row[]>(() => !target ? rows : target.kind === "variable" ? variableUsages(refactorProject, target)
    : projectReferences(project, target), [project, refactorProject, rows, target]);
  const content = useMemo(() => mode === "content" && !target ? searchProjectContent(refactorProject, deferredQuery, {matchCase, limit: RESULT_LIMIT})
    : null, [mode, target, refactorProject, deferredQuery, matchCase]);
  const matching = useMemo<Row[]>(() => content ? content.rows : searchProject(references as unknown as ProjectSearchRow[], query, target ? "" : kind) as unknown as Row[],
    [content, references, query, kind, target]);
  const total = content ? content.total : matching.length;
  const current = target && rows.find(row => sameTarget(row.target, target));
  const open = (location: RefactorLocation) => {
    if (location.kind === "taskVariables") {
      if (onOpenTaskVariables) onOpenTaskVariables(location.taskId);
      else onOpen({ kind: "task", id: location.taskId });
    } else onOpen(location);
  };
  const switchTarget = (next?: Target) => {
    setTarget(next);
    setRename(null);
    setQuery("");
  };
  const currentRename = renameRequest(target);
  const title = rename ? "Rename and Update References" : target ? "Find References" : "Project Search";
  return <ModalLayer><section className="project-search" role="dialog" aria-modal="true" aria-labelledby="project-search-title"
    onKeyDown={event => {
      if (event.key === "Escape") { event.stopPropagation(); if (rename) setRename(null); else onClose(); }
    }}>
    <header>
      <div><h2 id="project-search-title">{title}</h2>{current && <span>{current.name} · {current.kind}</span>}</div>
      <button type="button" aria-label="Close project search" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    {rename && onRefactor ? <div className="project-search-results">
      <RefactorRenamePanel project={refactorProject} request={rename} onCancel={() => setRename(null)} onOpen={open}
        onApply={(apply, summary) => { onRefactor(apply, summary); onClose(); }}/>
    </div> : <>
      <div className="project-search-controls">
        {target && <button type="button" onClick={() => switchTarget()}>Back to search</button>}
        {target && currentRename && onRefactor && <button type="button" onClick={() => setRename(currentRename)}>Rename…</button>}
        {!target && <div className="project-search-modes" role="group" aria-label="Search in">
          <button type="button" aria-pressed={mode === "names"} onClick={() => setMode("names")}>Names</button>
          <button type="button" aria-pressed={mode === "content"} onClick={() => setMode("content")}>Contents</button>
        </div>}
        <label><Search aria-hidden="true"/><input autoFocus aria-label={target ? "Filter references" : mode === "content" ? "Search project contents" : "Search project"}
          placeholder={target ? "Filter references…" : mode === "content" ? "Text in mappings, conditions, settings, property values…" : "Search by name, folder, or activity type…"} value={query}
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && matching[0]) { event.preventDefault(); open(matching[0].location); }
          }}/></label>
        {!target && mode === "names" && <select aria-label="Object type" value={kind} onChange={event => setKind(event.target.value)}>
          <option value="">All object types</option>
          {[...projectSearchKinds, "Variable"].map(value => <option key={value}>{value}</option>)}
        </select>}
        {!target && mode === "content" && <label className="project-search-check"><input type="checkbox" checked={matchCase}
          onChange={event => setMatchCase(event.target.checked)}/>Match case</label>}
      </div>
      <div className="project-search-results">
        <p role="status">{content && query.trim().length < 2 ? "Type at least 2 characters to search inside the project."
          : `${total > RESULT_LIMIT ? `Showing ${RESULT_LIMIT} of ${total}` : total} ${target ? "references" : content ? "matches" : "results"}`}</p>
        {!matching.length && (!content || query.trim().length >= 2) && <p>{target ? "No matching configured references." : content ? "No matching text. Secrets and password properties are never searched." : "No matching project objects."}</p>}
        {matching.length > 0 && <ul>{matching.slice(0, RESULT_LIMIT).map(row => <li key={row.key}>
          <button type="button" className="project-search-open" onClick={() => open(row.location)}>
            <strong>{row.name}</strong><small>{row.kind} · {row.detail}</small>
            {row.snippet && <code className="project-search-snippet"><Highlight text={row.snippet} query={deferredQuery} matchCase={matchCase}/></code>}
          </button>
          {row.target && <button type="button" aria-label={`Find references to ${row.name}`}
            onClick={() => switchTarget(row.target)}>Find References</button>}
          {onRefactor && renameRequest(row.target) && <button type="button" aria-label={`Rename ${row.name} and update references`}
            onClick={() => { setTarget(row.target); setRename(renameRequest(row.target)); }}>Rename…</button>}
        </li>)}</ul>}
      </div>
    </>}
    <footer>{!rename && target && <small>{target.kind === "activity" ? "Shows explicit references within this task. Implicit inputs such as last depend on the execution path."
      : target.kind === "variable" ? "Shows every activity, group and transition in this task that reads or writes the variable."
      : "Shows configured references. Runtime-generated targets require runtime inspection."}</small>}
      {rename && <small>Nothing changes until you apply. Undo (Ctrl+Z) restores the previous names.</small>}
      <button type="button" onClick={onClose}>Close</button></footer>
  </section></ModalLayer>;
}
