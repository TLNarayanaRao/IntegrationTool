// Filter box, keyboard commands and dragging for Project Explorer.
import type { DragEvent, KeyboardEvent, RefObject } from "react";
import { ChevronsDownUp, ChevronsUpDown } from "lucide-react";
import type { PackageCategory } from "./ProjectPackages";
import "./explorer-tools.css";

export type ExplorerRow = { type: "task" | "resource" | "schema" | "property" | "test"; id: string };
export type ExplorerTarget = { root: string; path?: string };

/** A click on a folder only selects it, so the keyboard uses its + or − box too. */
const toggleRow = (row: HTMLElement) => row.querySelector<HTMLElement>(".tree-box")?.click();
const rowsOf = (tree: Element | null) => [...tree?.querySelectorAll<HTMLButtonElement>("button.tree-row:not(:disabled)") || []];

export function ExplorerFilter({ query, onQuery, tree, onExpand, onCollapse }: {
  query: string; onQuery: (query: string) => void; tree: RefObject<HTMLDivElement | null>; onExpand: () => void; onCollapse: () => void;
}) {
  return <div className="explorer-filter">
    <input type="search" value={query} placeholder="Find in explorer…" aria-label="Find in Project Explorer" autoComplete="off" spellCheck={false}
      onChange={event => onQuery(event.target.value)}
      onKeyDown={event => {
        if (event.key === "Escape" && query) { event.stopPropagation(); onQuery(""); }
        else if (event.key === "ArrowDown") { event.preventDefault(); rowsOf(tree.current)[0]?.focus(); }
      }}/>
    <button type="button" title="Expand all" aria-label="Expand all explorer folders" onClick={onExpand}><ChevronsUpDown aria-hidden="true"/></button>
    <button type="button" title="Collapse all" aria-label="Collapse all explorer folders" onClick={onCollapse}><ChevronsDownUp aria-hidden="true"/></button>
  </div>;
}

/** What a row stands for: an item, and the folder that Paste should use. */
export function explorerRow(row: HTMLElement): { item?: ExplorerRow; target?: ExplorerTarget } {
  if (row.dataset.explorerRoot) return { target: { root: row.dataset.explorerRoot } };
  if (row.dataset.explorerProperty) return { item: { type: "property", id: row.dataset.explorerProperty }, target: { root: "properties" } };
  if (row.dataset.explorerTest) return { item: { type: "test", id: row.dataset.explorerTest }, target: { root: "tests" } };
  let key: unknown;
  try { key = JSON.parse(row.dataset.navigationKey || "null"); } catch { return {}; }
  if (!Array.isArray(key)) return {};
  if (key[0] === "package") return { target: { root: key[1], path: key[2] } };
  const path = row.dataset.explorerPackage;
  return ["task", "resource", "schema"].includes(key[0]) ? { item: { type: key[0], id: key[1] }, target: { root: `${key[0]}s`, path } } : {};
}

/**
 * Keys pressed in the tree belong to the explorer. Without this, Delete and
 * Ctrl+C/X/V acted on the activity selected in the canvas instead.
 */
export function explorerKeyDown(event: KeyboardEvent<HTMLElement>, act: {
  rename: (item: ExplorerRow) => void; remove: (item: ExplorerRow) => void; copy: (item: ExplorerRow) => void;
  duplicate: (item: ExplorerRow, target: ExplorerTarget) => void; paste: (target: ExplorerTarget) => void; renameProject: () => void;
}) {
  const row = (event.target as Element).closest<HTMLButtonElement>("button.tree-row");
  if (!row || event.altKey) return;
  const command = event.ctrlKey || event.metaKey, key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  const { item, target } = explorerRow(row);
  let run: (() => void) | undefined;
  if (command && !event.shiftKey) {
    if (key === "c") run = () => item && act.copy(item);
    else if (key === "x") run = () => {};
    else if (key === "v") run = () => target && act.paste(target);
    else if (key === "d") run = () => item && target && act.duplicate(item, target);
  } else if (!command && !event.shiftKey) {
    const rows = rowsOf(event.currentTarget), index = rows.indexOf(row), expanded = row.getAttribute("aria-expanded");
    const depth = (entry: Element) => {
      let levels = 0;
      for (let level = entry.closest(".tree-level"); level; level = level.parentElement!.closest(".tree-level")) levels++;
      return levels;
    };
    if (key === "ArrowDown") run = () => rows[index + 1]?.focus();
    else if (key === "ArrowUp") run = () => rows[index - 1]?.focus();
    else if (key === "Home") run = () => rows[0]?.focus();
    else if (key === "End") run = () => rows[rows.length - 1]?.focus();
    else if (key === "ArrowRight") run = () => expanded === "false" ? toggleRow(row) : expanded === "true" ? rows[index + 1]?.focus() : undefined;
    else if (key === "ArrowLeft") run = () => expanded === "true" ? toggleRow(row)
      : rows.slice(0, index).reverse().find(entry => entry.hasAttribute("aria-expanded") && depth(entry) < depth(row))?.focus();
    else if (key === "F2") run = () => item ? act.rename(item) : row.dataset.navigationKey === "project" ? act.renameProject() : undefined;
    else if (key === "Delete" || key === "Backspace") run = () => item && act.remove(item);
  }
  if (!run) return;
  event.preventDefault();
  event.stopPropagation();
  run();
}

// The content of a drag cannot be read until it is dropped, so the category is also part of its type.
const dragType = (category: PackageCategory) => `application/x-mina-${category}`;
export function startExplorerDrag(event: DragEvent, category: PackageCategory, projectId: string, id: string) {
  event.dataTransfer.setData(dragType(category), JSON.stringify({ projectId, id }));
  event.dataTransfer.effectAllowed = "copyMove";
}
export const carriesExplorerItem = (event: DragEvent, category: PackageCategory) => event.dataTransfer.types.includes(dragType(category));
/** The id dropped, or nothing when it comes from another project. */
export function droppedExplorerItem(event: DragEvent, category: PackageCategory, projectId: string): string {
  try {
    const value = JSON.parse(event.dataTransfer.getData(dragType(category)));
    return value.projectId === projectId ? String(value.id) : "";
  } catch { return ""; }
}
