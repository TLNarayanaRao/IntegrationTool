// Libraries, Lookup Tables, Shared Variables and Task Variables in Project
// Explorer, with the context menu of each row.
import { useState, type MouseEvent, type ReactNode } from "react";
import { BookOpen, ChevronDown, ChevronRight, Download, LibraryBig, Plus, Search, Settings2, ShieldCheck, Table2, Trash2, Upload } from "lucide-react";
import ResourceVendorIcon from "./ResourceVendorIcon";
import ViewportMenu from "./ViewportMenu";
import { SharedVariableIcon, TaskVariableIcon } from "./VariableIcons";
import { sharedVariableKey } from "./sharedVariableResources";
import type { SharedConnection } from "./SharedConnectionSelect";
import type { LibraryDialogMode, LibraryPin } from "./IntegrationLibraries";
import type { SharedVariable, TaskVariable } from "./TaskVariablesDialog";
import type { ReferenceTarget, SearchProject } from "./projectSearch";
import type { RefactorLocation, VariableTarget } from "./studioRefactor";
import { askToDelete } from "./deletePrompt";
import "./resource-folders.css";

export type ResourceTarget = ReferenceTarget | VariableTarget;
type Target = ResourceTarget;
type FolderProject = {
  resources: SharedConnection[]; libraries?: LibraryPin[]; lookup_tables?: Record<string, Record<string, Record<string, unknown>>>;
  shared_variables?: SharedVariable[]; process?: unknown;
  tasks: { id: string; name: string; package_path?: string; library_origin?: unknown; task_variables?: TaskVariable[] }[];
};
type Command = { label: string; detail: string; icon: ReactNode; run: () => void; disabled?: boolean };

export default function ResourceFolders<P extends FolderProject>({ project, open: saved, matches, toggle, readOnly, onLibraries, onLookups, onSharedVariables, onTaskVariables, onReferences, onOpenReference, onTest, onChange }: {
  project: P; open: Record<string, boolean | undefined>; matches?: (...text: (string | undefined)[]) => boolean; toggle: (folder: string) => void; readOnly: boolean;
  onLibraries: (mode: LibraryDialogMode, alias?: string) => void; onLookups: (table: string) => void;
  onSharedVariables: (id: string) => void; onTaskVariables: (taskId?: string, name?: string) => void;
  onReferences: (target: Target) => void; onOpenReference: (location: RefactorLocation) => void; onTest: (id: string) => void; onChange: (apply: (project: P) => P) => void;
}) {
  const [menu, setMenu] = useState<{ x: number; y: number; title: string; commands: Command[] } | null>(null);
  const context = (title: string, commands: Command[]) => (event: MouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    setMenu({ x: event.clientX, y: event.clientY, title, commands });
  };
  const references = (target: Target): Command => ({ label: "Find References", detail: "Show where this project uses it", icon: <Search/>, run: () => onReferences(target) });
  const remove = (name: string, target: Target, apply: (project: P) => P): Command => ({
    label: "Remove", detail: "Remove from this project", icon: <Trash2/>, disabled: readOnly, run: () => void (async () => {
      const references = (await import("./deleteReferences")).objectDeleteReferences(project as unknown as SearchProject, target);
      if (await askToDelete({ title: `Delete ${name}?`, message: "Undo (Ctrl+Z) restores it.", references, onOpen: onOpenReference })) onChange(apply);
    })(),
  });
  // While the explorer is filtered, only folders with a match are listed, and they are open.
  const keep = <T,>(items: T[], text: (item: T) => (string | undefined)[]) => matches ? items.filter(item => matches(...text(item))) : items;
  const chevron = (folder: string) => open[folder] ? <ChevronDown/> : <ChevronRight/>;
  const tables = project.lookup_tables || {};
  const pins = keep(project.libraries || [], pin => [pin.library.name, pin.alias]), shared = keep(project.shared_variables || [], variable => [variable.name]);
  const names = keep(Object.keys(tables).sort((a, b) => a.localeCompare(b)), name => [name]);
  const owners = project.tasks.filter(item => !item.library_origin);
  const variables = keep(owners.flatMap(owner => (owner.task_variables || []).map(variable => ({ owner, variable }))), ({ owner, variable }) => [owner.name, variable.name]);
  const counts: Record<string, number> = { Libraries: pins.length, LookupTables: names.length, SharedVariables: shared.length, TaskVariables: variables.length };
  const open = matches ? { ...Object.fromEntries(Object.entries(counts).map(([folder, count]) => [folder, count > 0])), Connections: true } as typeof saved : saved;
  const listed = (folder: string) => !matches || counts[folder] > 0;
  const importLibrary: Command = { label: "Import Integration Library", detail: "Add a release from the catalog or a file", icon: <Download/>, run: () => onLibraries("install") };
  const libraryCommand = (alias: string): Command => ({ label: "Open Library", detail: "Contents, usage, updates and removal", icon: <BookOpen/>, run: () => onLibraries("install", alias) });
  const manageTables: Command = { label: "Manage Lookup Tables", detail: "Create, import and edit tables", icon: <Table2/>, run: () => onLookups("") };
  const manageShared: Command = { label: "Manage Shared Variables", detail: "Add and edit variables", icon: <Plus/>, run: () => onSharedVariables("") };
  const manageTask: Command = { label: "Manage Task Variables", detail: "Add and edit variables", icon: <Plus/>, disabled: !owners.length, run: () => onTaskVariables() };

  return <>
    {open.Connections && keep(project.resources.filter(item => item.library_origin?.public), item => [item.name, item.type]).map(item => (
      <button type="button" key={item.id} className="tree-row indent3"
        title={`${item.name} · Imported from library ${item.library_origin!.alias} ${item.library_origin!.version} · Read only`}
        onClick={() => onLibraries("install", item.library_origin!.alias)}
        onContextMenu={context(item.name, [libraryCommand(item.library_origin!.alias), references({ kind: "resource", id: item.id }),
          { label: "Test Connection", detail: "Check it with an environment's values", icon: <ShieldCheck/>, run: () => onTest(item.id) }])}>
        <ResourceVendorIcon type={item.type} role={item.config?.connectorMode}/>
        <span className="explorer-item-name">{item.name}</span>
        <small className="task-variable-owner-name">Library · {item.library_origin!.alias}</small>
      </button>
    ))}
    {listed("Libraries") && <button type="button" className="tree-row indent2" aria-expanded={!!open.Libraries} onClick={() => toggle("Libraries")}
      onContextMenu={context("Libraries", [importLibrary,
        { label: "Create Integration Library", detail: "Publish Subtasks, connections and schemas", icon: <LibraryBig/>, run: () => onLibraries("publish") }])}>
      {chevron("Libraries")}<LibraryBig/> Libraries <small>{pins.length}</small>
    </button>}
    {open.Libraries && <>
      {!matches && <button type="button" className="tree-row indent3" title="Import Integration Library" onClick={() => onLibraries("install")}>
        <Download/><span className="explorer-item-name">Import Integration Library</span>
      </button>}
      {pins.map(pin => <button type="button" key={pin.alias} className="tree-row indent3"
        title={`${pin.library.name} · ${pin.alias} · ${pin.library.version}`} onClick={() => onLibraries("install", pin.alias)}
        onContextMenu={context(`${pin.library.name} (${pin.alias})`, [libraryCommand(pin.alias),
          { label: "Export Library", detail: "Save this release as an .mlib file", icon: <Upload/>, disabled: pin.requires_republish, run: () => onLibraries("export", pin.alias) }])}>
        <BookOpen/><span className="explorer-item-name">{pin.library.name} ({pin.alias})</span><small>{pin.library.version}</small>
      </button>)}
    </>}
    {listed("LookupTables") && <button type="button" className="tree-row indent2" aria-expanded={!!open.LookupTables} onClick={() => toggle("LookupTables")}
      onContextMenu={context("Lookup Tables", [manageTables])}>
      {chevron("LookupTables")}<Table2/> Lookup Tables <small>{names.length}</small>
    </button>}
    {open.LookupTables && <>
      {!matches && <button type="button" className="tree-row indent3" onClick={() => onLookups("")}>
        <Table2/><span className="explorer-item-name">Manage lookup tables</span>
      </button>}
      {names.map(name => <button type="button" key={name} className="tree-row indent3" title={name} onClick={() => onLookups(name)}
        onContextMenu={context(name, [
          { label: "Edit Table", detail: "Entries, name and environment overrides", icon: <Settings2/>, run: () => onLookups(name) },
          references({ kind: "lookup", id: name }),
          remove(name, { kind: "lookup", id: name }, current => ({ ...current, lookup_tables: Object.fromEntries(Object.entries(current.lookup_tables || {}).filter(([key]) => key !== name)) })),
        ])}>
        <Table2/><span className="explorer-item-name">{name}</span><small>{Object.keys(tables[name]["*"] || {}).length}</small>
      </button>)}
    </>}
    {listed("SharedVariables") && <button type="button" className="tree-row indent2" aria-expanded={!!open.SharedVariables} onClick={() => toggle("SharedVariables")}
      onContextMenu={context("Shared Variables", [manageShared])}>
      {chevron("SharedVariables")}<SharedVariableIcon/> Shared Variables <small>{shared.length}</small>
    </button>}
    {open.SharedVariables && <>
      {!matches && <button type="button" className="tree-row indent3" onClick={() => onSharedVariables("")}>
        <SharedVariableIcon/><span className="explorer-item-name">Manage shared variables</span>
      </button>}
      {shared.map(variable => {
        const id = sharedVariableKey(variable), target: Target = { kind: "sharedVariable", id };
        return <button type="button" className="tree-row indent3" key={id} onClick={() => onSharedVariables(id)}
          onContextMenu={context(variable.name, [
            { label: "Edit Variable", detail: "Name, type, scope and initial value", icon: <Settings2/>, run: () => onSharedVariables(id) }, references(target),
            remove(variable.name, target, current => ({ ...current, shared_variables: (current.shared_variables || []).filter(item => sharedVariableKey(item) !== id) })),
          ])}>
          <SharedVariableIcon scope={variable.scope}/><span className="explorer-item-name" title={variable.name}>{variable.name}</span>
          <small>{variable.scope === "job" ? "Job" : "Application"}</small>
        </button>;
      })}
    </>}
    {listed("TaskVariables") && <button type="button" className="tree-row indent2" aria-expanded={!!open.TaskVariables} onClick={() => toggle("TaskVariables")}
      onContextMenu={context("Task Variables", [manageTask])}>
      {chevron("TaskVariables")}<TaskVariableIcon aria-hidden="true"/> Task Variables <small>{variables.length}</small>
    </button>}
    {open.TaskVariables && <>
      {!matches && <button type="button" className="tree-row indent3" disabled={!owners.length} onClick={() => onTaskVariables()}>
        <TaskVariableIcon aria-hidden="true"/><span className="explorer-item-name">Manage task variables</span>
      </button>}
      {variables.map(({ owner, variable }) => {
        const target: Target = { kind: "variable", taskId: owner.id, id: variable.name };
        return <button type="button" className="tree-row indent3" key={`${owner.id}:${variable.name}`}
          title={`${owner.package_path || "Default"}/${owner.name} · ${variable.name}`} onClick={() => onTaskVariables(owner.id, variable.name)}
          onContextMenu={context(`${owner.name} · ${variable.name}`, [
            { label: "Edit Variable", detail: "Name, type and initial value", icon: <Settings2/>, run: () => onTaskVariables(owner.id, variable.name) }, references(target),
            remove(variable.name, target, current => ({ ...current, process: undefined, tasks: current.tasks.map(item => item.id === owner.id
              ? { ...item, task_variables: item.task_variables?.filter(entry => entry.name !== variable.name) } : item) })),
          ])}>
          <TaskVariableIcon aria-hidden="true"/><span className="explorer-item-name">{variable.name}</span><small className="task-variable-owner-name">{owner.name}</small>
        </button>;
      })}
    </>}
    {menu && <ViewportMenu className="canvas-menu resource-menu" role="group" aria-label={`${menu.title} commands`} x={menu.x} y={menu.y} close={() => setMenu(null)}>
      <b>{menu.title}</b>
      {menu.commands.map(command => <button type="button" key={command.label} disabled={command.disabled} onClick={() => { setMenu(null); command.run(); }}>
        {command.icon}<span><b>{command.label}</b><small>{command.detail}</small></span></button>)}
    </ViewportMenu>}
  </>;
}
