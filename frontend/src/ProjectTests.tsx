// The Tests folder of Project Explorer: the MYPYUnit suites saved with the project.
import { useState, type MouseEvent } from "react";
import { ClipboardCopy, FlaskConical, FolderOpen, Plus, ShieldCheck, Trash2 } from "lucide-react";
import ViewportMenu from "./ViewportMenu";
import { folderClick, TreeBox, TreeLevel, TreeNode } from "./ExplorerTree";
import { askToDelete } from "./deletePrompt";
import type { ProjectTestSuites } from "./mypyUnitProjectSuites";

export async function removeTestSuite(name: string, change: (apply: (suites: ProjectTestSuites) => ProjectTestSuites) => void) {
  if (await askToDelete({ title: `Delete the test suite “${name}”?`, message: "Undo (Ctrl+Z) restores it.", harmless: true }))
    change(suites => Object.fromEntries(Object.entries(suites).filter(([key]) => key !== name)));
}

/** A copy of a suite under a free name. */
export function copyTestSuite(suites: ProjectTestSuites, name: string): ProjectTestSuites {
  const used = new Set(Object.keys(suites).map(key => key.toLowerCase())), base = `${Array.from(name).slice(0, 110).join("")}-Copy`;
  let copy = base;
  for (let index = 2; used.has(copy.toLowerCase()); index++) copy = `${base}-${index}`;
  return { ...suites, [copy]: structuredClone(suites[name]) };
}

export default function ProjectTests({ suites, open, matches, toggle, selected, select, readOnly, onOpen, onChange }: {
  suites: ProjectTestSuites; open: boolean; matches?: (...text: (string | undefined)[]) => boolean; toggle: () => void; selected: boolean; select: () => void; readOnly: boolean;
  /** Opens a suite; an empty name starts a new one. */
  onOpen: (name: string) => void; onChange: (apply: (suites: ProjectTestSuites) => ProjectTestSuites) => void;
}) {
  const [menu, setMenu] = useState<{ x: number; y: number; suite?: string } | null>(null);
  const names = Object.keys(suites).filter(name => !matches || matches(name)).sort((a, b) => a.localeCompare(b));
  const context = (suite?: string) => (event: MouseEvent) => { event.preventDefault(); event.stopPropagation(); setMenu({ x: event.clientX, y: event.clientY, suite }); };
  const command = (label: string, detail: string, Icon: typeof Plus, run: () => void, disabled = false) =>
    <button type="button" disabled={disabled} onClick={() => { setMenu(null); run(); }}><Icon/><span><b>{label}</b><small>{detail}</small></span></button>;
  const suite = menu?.suite, full = Object.keys(suites).length >= 32;
  return <TreeNode>
    <button type="button" className={`tree-row${selected ? " active" : ""}`} aria-expanded={open} data-explorer-root="tests" title="MYPYUnit suites of this project. Right-click to create one" onClick={folderClick(select, toggle)} onContextMenu={context()}>
      <TreeBox open={open}/><FlaskConical aria-hidden="true"/> Tests <small>{names.length}</small>
    </button>
    {open && <TreeLevel>
      {names.map(name => {
        const cases = Array.isArray(suites[name]?.cases) ? (suites[name].cases as unknown[]).length : 0;
        return <TreeNode key={name}><button type="button" className="tree-row" data-explorer-test={name} title={name} onClick={() => onOpen(name)} onContextMenu={context(name)}>
          <ShieldCheck aria-hidden="true"/><span className="explorer-item-name">{name}</span><small>{cases} case{cases === 1 ? "" : "s"}</small>
        </button></TreeNode>;
      })}
      {!matches && <TreeNode><button type="button" className="tree-row" disabled={readOnly || full} onClick={() => onOpen("")}>
        <Plus aria-hidden="true"/><span className="explorer-item-name">New test suite</span>
      </button></TreeNode>}
    </TreeLevel>}
    {menu && <ViewportMenu className="canvas-menu resource-menu" role="group" aria-label={`${suite ?? "Tests"} commands`} x={menu.x} y={menu.y} close={() => setMenu(null)}>
      <b>{suite ?? "Tests"}</b>
      {suite !== undefined && command("Open Suite", "Edit, validate and run its cases", FolderOpen, () => onOpen(suite), readOnly)}
      {suite !== undefined && command("Duplicate", "Add a copy next to this suite", ClipboardCopy, () => onChange(current => copyTestSuite(current, suite)), readOnly || full)}
      {suite !== undefined && command("Remove", "Remove from this project", Trash2, () => void removeTestSuite(suite, onChange), readOnly)}
      {command("New Test Suite", "Test a task with inputs, mocks and checks", Plus, () => onOpen(""), readOnly || full)}
    </ViewportMenu>}
  </TreeNode>;
}