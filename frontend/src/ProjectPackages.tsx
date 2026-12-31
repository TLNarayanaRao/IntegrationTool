import { useState, type DragEvent, type MouseEvent, type ReactNode } from "react";
import { ChevronDown, ChevronRight, Folder, FolderOpen } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { locationKey } from "./studioNavigation";

export const DEFAULT_PACKAGE = "Default";
export type PackageCategory = "tasks" | "resources" | "schemas";
import { folderClick, TreeBox, TreeLevel, TreeNode } from "./ExplorerTree";
export type PackageCatalog = Partial<Record<PackageCategory, string[]>>;
type PackageItem = { id: string; package_path?: string };
const packagePattern = /^[\p{L}\p{N}_-]+(?:\/[\p{L}\p{N}_-]+){0,15}$/u;
const windowsDevice = /^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$/i;

export function packagePath(value?: string) {
  return value && value.length <= 1024 && packagePattern.test(value) ? value : DEFAULT_PACKAGE;
}

export function packagePaths(explicit: string[] = [], items: PackageItem[] = [], includeDefault = true) {
  const paths = new Set(includeDefault ? [DEFAULT_PACKAGE] : []);
  for (const candidate of [...explicit, ...items.map(item => item.package_path)]) {
    const segments = packagePath(candidate).split("/");
    segments.forEach((_, index) => paths.add(segments.slice(0, index + 1).join("/")));
  }
  return [...paths].sort((left, right) => left.localeCompare(right));
}

export function renamedPackagePath(path: string, from: string, to: string) {
  return path === from || path.startsWith(from + "/") ? to + path.slice(from.length) : path;
}

export const artifactNamePattern = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/;

export function PackageTree<T extends PackageItem>({ paths, items, isCollapsed, toggle, onSelect, onMenu, renderItem, category, selectedPath, accepts, onDropItem, children: extra }: {
  paths: string[];
  items: T[];
  /** More rows of this folder, below its packages. */
  children?: ReactNode[];
  isCollapsed: (path: string) => boolean;
  toggle: (path: string) => void;
  onSelect: (path: string) => void;
  onMenu: (event: MouseEvent, path: string) => void;
  renderItem: (item: T) => ReactNode;
  category: PackageCategory;
  selectedPath?: string;
  accepts?: (event: DragEvent) => boolean;
  onDropItem?: (event: DragEvent, path: string) => void;
}) {
  const [dropPath, setDropPath] = useState("");
  const dropProps = (path: string) => !accepts || !onDropItem ? {} : {
    onDragOver: (event: DragEvent) => {
      if (!accepts(event)) return;
      event.preventDefault(); event.stopPropagation();
      event.dataTransfer.dropEffect = "move";
      if (dropPath !== path) setDropPath(path);
    },
    onDragLeave: (event: DragEvent) => { if (!event.currentTarget.contains(event.relatedTarget as globalThis.Node | null)) setDropPath(""); },
    onDrop: (event: DragEvent) => {
      if (!accepts(event)) return;
      event.preventDefault(); event.stopPropagation();
      setDropPath("");
      onDropItem(event, path);
    },
  };
  const children = new Map<string, string[]>();
  const contents = new Map<string, T[]>();
  for (const path of paths) {
    const parent = path.slice(0, Math.max(0, path.lastIndexOf("/")));
    children.set(parent, [...(children.get(parent) || []), path]);
  }
  for (const item of items) {
    const path = packagePath(item.package_path);
    const entries = contents.get(path);
    if (entries) entries.push(item);
    else contents.set(path, [item]);
  }
  const render = (parent: string): ReactNode => children.get(parent)?.map(path => {
    const expanded = !isCollapsed(path);
    return <div className={`tree-node explorer-package${dropPath === path ? " drop-target" : ""}`} key={path} {...dropProps(path)}>
      <button type="button" className={`tree-row explorer-package-row${path === selectedPath ? " active" : ""}`}
        aria-expanded={expanded} aria-current={path === selectedPath ? "location" : undefined} title={path}
        data-navigation-key={locationKey({ kind: "package", category, path })}
        onClick={folderClick(() => onSelect(path), () => toggle(path))} onContextMenu={event => { event.preventDefault(); onMenu(event, path); }}>
        <TreeBox open={expanded}/>{expanded ? <FolderOpen/> : <Folder/>}
        <span className="explorer-item-name">{path.slice(path.lastIndexOf("/") + 1)}</span>
      </button>
      {expanded && (children.has(path) || contents.has(path)) && <TreeLevel>
        {render(path)}
        {contents.get(path)?.map(item => <TreeNode key={`item:${item.id}`}>{renderItem(item)}</TreeNode>)}
      </TreeLevel>}
    </div>;
  });
  return <TreeLevel>{render("")}{extra?.map((row, index) => <TreeNode key={`extra:${index}`}>{row}</TreeNode>)}</TreeLevel>;
}

export function PackageDialog({ paths, parent, moving, renaming, artifact = false, validateDestination, onClose, onSave }: {
  paths: string[];
  parent?: string;
  moving?: string;
  renaming?: string;
  artifact?: boolean;
  validateDestination?: (path:string) => string;
  onClose: () => void;
  onSave: (path: string) => void;
}) {
  const [name, setName] = useState(renaming?.split("/").pop() || "");
  const [destination, setDestination] = useState(moving || DEFAULT_PACKAGE);
  const segment = name.trim().replace(/\s+/g, "-");
  const candidate = parent ? `${parent}/${segment}` : segment;
  const renamedPaths = renaming ? paths.filter(path => path === renaming || path.startsWith(renaming + "/")) : [];
  const unaffected = new Set(paths.filter(path => !renamedPaths.includes(path)).map(path => path.toLowerCase()));
  const validPath = moving ? destination !== moving && paths.includes(destination) : artifact ?
    artifactNamePattern.test(segment) && !windowsDevice.test(segment.split(".")[0]) && segment !== renaming :
    !!segment && !segment.includes("/") && !windowsDevice.test(segment) && candidate.length <= 1024 && packagePattern.test(candidate) &&
    (renaming ? candidate !== renaming && renamedPaths.every(path => {
      const next = renamedPackagePath(path, renaming, candidate);
      return next.length <= 1024 && !unaffected.has(next.toLowerCase());
    }) :
      !paths.some(path => path.toLowerCase() === candidate.toLowerCase()));
  const conflict = validPath ? validateDestination?.(moving ? destination : candidate) : "";
  const valid = validPath && !conflict;
  const title = moving ? "Move to package" : artifact ? "Rename deployment package" : renaming ? "Rename package" : "Create package";
  return <ModalLayer className="modal-backdrop">
    <form className="runtime-modal rename-modal" role="dialog" aria-modal="true" aria-labelledby="object-package-title"
      onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}
      onSubmit={event => { event.preventDefault(); if (valid) onSave(moving ? destination : candidate); }}>
      <header><b id="object-package-title">{title}</b>
        <button type="button" aria-label="Close package dialog" onClick={onClose}>×</button></header>
      <main>{moving ? <label>Destination package<select autoFocus value={destination} onChange={event => setDestination(event.target.value)}>
        {paths.map(path => <option key={path}>{path}</option>)}
      </select></label> : <>
        {parent && <small>Parent package · {parent}</small>}
        <label>{artifact ? "Artifact name" : "Package name"}<input autoFocus onFocus={event => event.target.select()} value={name} onChange={event => setName(event.target.value)} maxLength={artifact ? undefined : 64} required/></label>
        <small>{artifact ? "This changes the name of future exports. The version and other settings are kept." : "Use letters, numbers, underscores, or hyphens. Spaces become hyphens."}</small>
        {segment && segment !== renaming?.split("/").pop() && !validPath && <small role="alert">{artifact ? "Use a valid artifact name: letters, numbers, dots, underscores, or hyphens." : "Enter a valid package name that is unique in this folder."}</small>}
      </>}{conflict && <small role="alert">{conflict}</small>}</main>
      <footer><button type="button" onClick={onClose}>Cancel</button>
        <button type="submit" className="primary" disabled={!valid}>{moving ? "Move" : renaming ? "Rename" : "Create package"}</button></footer>
    </form>
  </ModalLayer>;
}
