// Resources > Files, and the folders the user makes beside it, in Project Explorer.
import { lazy, Suspense, useRef, useState, type DragEvent, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { ClipboardCopy, Download, File as FileIcon, FilePlus2, FileImage, FileText, Folder, FolderInput, FolderOpen, FolderPlus, Settings2, Trash2, Upload } from "lucide-react";
import ViewportMenu from "./ViewportMenu";
import { folderClick, TreeBox, TreeLevel, TreeNode } from "./ExplorerTree";
import { askToDelete } from "./deletePrompt";
import type { RefactorLocation } from "./studioRefactor";
import { addFiles, fileBytes, fileFolders, filePath, fileReference, FILES_FOLDER, fileSize, imageType, movePath, pathReferences, readChosenFiles, removePath, sizeText, type FilesProject, type ProjectFile } from "./resourceFiles";

const FileDialogs = lazy(() => import("./ExplorerFileDialogs"));

export type FilesDialog = { kind: "folder"; parent: string } | { kind: "renameFolder"; folder: string }
  | { kind: "newFile"; parent: string } | { kind: "rename" | "move" | "open"; file: string };
type Project = FilesProject & Parameters<typeof pathReferences>[0] & { id: string };
type Command = [label: string, detail: string, Icon: typeof FileIcon, run: () => void, disabled?: boolean];
const DRAG = "application/x-mina-file";

export default function ExplorerFiles<P extends Project>({ project, matches, readOnly, open, toggle, selected, select, dialog, setDialog, onChange, onOpenReference, onDownload, notify }: {
  project: P; matches?: (...text: (string | undefined)[]) => boolean; readOnly: boolean;
  /** Folders are closed until the user opens them; keys are files:<path>. */
  open: Record<string, boolean | undefined>; toggle: (key: string, open?: boolean) => void;
  selected: string; select: (key: string) => void;
  dialog: FilesDialog | null; setDialog: (dialog: FilesDialog | null) => void;
  onChange: (apply: (project: P) => P) => void; onOpenReference: (location: RefactorLocation) => void;
  onDownload: (blob: Blob, name: string) => void; notify: (level: "INFO" | "WARN", message: string) => void;
}) {
  const [menu, setMenu] = useState<{ x: number; y: number; title: string; commands: Command[] } | null>(null);
  const [dropFolder, setDropFolder] = useState("");
  const filesInput = useRef<HTMLInputElement>(null), folderInput = useRef<HTMLInputElement>(null);
  const target = useRef<{ folder: string; replace?: string }>({ folder: FILES_FOLDER });
  const files = (project.files || []).filter(file => !matches || matches(file.folder, file.name));
  const folders = matches ? fileFolders({ files }).filter(folder => files.some(file => file.folder === folder || file.folder.startsWith(`${folder}/`))) : fileFolders(project);
  const isOpen = (folder: string) => !!matches || !!open[`files:${folder}`];
  const reveal = (folder: string) => folder.split("/").forEach((_, index, parts) => toggle(`files:${parts.slice(0, index + 1).join("/")}`, true));

  const receive = async (chosen: File[], folder: string, replace?: string) => {
    if (!chosen.length) return;
    const read = await readChosenFiles(chosen, folder);
    const added = replace && read.files.length ? [{ ...project.files!.find(file => filePath(file) === replace)!, content: read.files[0].content }] : read.files;
    const result = read.error ? read : addFiles(project, added, !!replace);
    if (result.error) { notify("WARN", result.error); return; }
    onChange(current => { const next = addFiles(current, added, !!replace); return next.error ? current : next.project; });
    reveal(folder);
    notify("INFO", replace ? `Replaced the content of ${replace}.` : `Added ${added.length} file${added.length === 1 ? "" : "s"} to ${folder}.`);
  };
  const choose = (folder: string, whole = false, replace?: string) => {
    target.current = { folder, replace };
    const input = (whole ? folderInput : filesInput).current!;
    if (whole) input.webkitdirectory = true;
    input.multiple = !replace;
    input.click();
  };
  const copyPath = async (file: ProjectFile) => {
    try { await navigator.clipboard.writeText(fileReference(file)); notify("INFO", `Copied ${fileReference(file)}. Paste it into a file path setting of an activity or connection.`); }
    catch { notify("WARN", `The browser did not allow copying. The path is ${fileReference(file)}`); }
  };
  const remove = async (path: string, folder: boolean) => {
    const inside = folder ? (project.files || []).filter(file => file.folder === path || file.folder.startsWith(`${path}/`)).length : 0;
    if (!await askToDelete({ title: `Delete the ${folder ? "folder" : "file"} “${path}”?`, references: pathReferences(project, path, folder), onOpen: onOpenReference,
      message: `${inside ? `Its ${inside} file${inside === 1 ? " is" : "s are"} deleted too. ` : ""}Undo (Ctrl+Z) restores it.` })) return;
    onChange(current => removePath(current, path, folder));
  };
  const move = (path: string, folder: string) => {
    const file = project.files?.find(item => filePath(item) === path);
    if (!file || file.folder === folder) return;
    if (project.files!.some(item => filePath(item).toLowerCase() === `${folder}/${file.name}`.toLowerCase())) { notify("WARN", `${folder} already contains ${file.name}.`); return; }
    onChange(current => movePath(current, path, `${folder}/${file.name}`, false));
    reveal(folder);
    notify("INFO", `Moved ${file.name} to ${folder}. Settings that use it were updated.`);
  };

  const folderCommands = (folder: string): Command[] => [
    ["Add Files…", "Any type of file from this computer", Upload, () => choose(folder), readOnly],
    ["Add a Folder…", "With its subfolders and files", FolderInput, () => choose(folder, true), readOnly],
    ["New Folder", `Create a folder inside ${folder}`, FolderPlus, () => setDialog({ kind: "folder", parent: folder }), readOnly],
    ["New Text File", "Start with an empty file", FilePlus2, () => setDialog({ kind: "newFile", parent: folder }), readOnly],
    ...(folder === FILES_FOLDER ? [] : [
      ["Rename Folder", "Settings that use its files are updated", Settings2, () => setDialog({ kind: "renameFolder", folder }), readOnly],
      ["Delete Folder", "With everything in it", Trash2, () => void remove(folder, true), readOnly]] satisfies Command[]),
  ];
  const fileCommands = (file: ProjectFile): Command[] => { const path = filePath(file); return [
    ["Open", "View or edit it", FolderOpen, () => setDialog({ kind: "open", file: path })],
    ["Copy Path", "For a file path setting", ClipboardCopy, () => void copyPath(file)],
    ["Download", "Save a copy on this computer", Download, () => onDownload(new Blob([fileBytes(file)]), file.name)],
    ["Replace Content…", "Keep the name and path", Upload, () => choose(file.folder, false, path), readOnly],
    ["Rename", "Settings that use it are updated", Settings2, () => setDialog({ kind: "rename", file: path }), readOnly],
    ["Move to Folder…", "Settings that use it are updated", FolderInput, () => setDialog({ kind: "move", file: path }), readOnly],
    ["Delete", "Remove from this project", Trash2, () => void remove(path, false), readOnly],
  ]; };
  const context = (title: string, commands: Command[]) => (event: MouseEvent) => {
    event.preventDefault(); event.stopPropagation(); setMenu({ x: event.clientX, y: event.clientY, title, commands });
  };
  const keys = (rename: () => void, removeIt: () => void) => (event: KeyboardEvent) => {
    if (readOnly || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || !["F2", "Delete"].includes(event.key)) return;
    event.preventDefault(); event.stopPropagation(); (event.key === "F2" ? rename : removeIt)();
  };
  const accepts = (event: DragEvent) => !readOnly && (event.dataTransfer.types.includes("Files") || event.dataTransfer.types.includes(DRAG));
  const dropOn = (folder: string) => ({
    onDragOver: (event: DragEvent) => {
      if (!accepts(event)) return;
      event.preventDefault(); event.stopPropagation(); event.dataTransfer.dropEffect = event.dataTransfer.types.includes("Files") ? "copy" : "move";
      if (dropFolder !== folder) setDropFolder(folder);
    },
    onDragLeave: (event: DragEvent) => { if (!event.currentTarget.contains(event.relatedTarget as globalThis.Node | null)) setDropFolder(""); },
    onDrop: (event: DragEvent) => {
      if (!accepts(event)) return;
      event.preventDefault(); event.stopPropagation(); setDropFolder("");
      const moved = event.dataTransfer.getData(DRAG);
      if (moved) { const from = JSON.parse(moved); if (from.project === project.id) move(from.path, folder); else notify("WARN", "This file belongs to another project. Download it there and add it here."); return; }
      // A dropped folder has no readable content of its own.
      const entries = [...event.dataTransfer.items].map(item => item.webkitGetAsEntry?.()), dropped = [...event.dataTransfer.files];
      if (entries.some(entry => entry?.isDirectory)) { notify("WARN", "Use Add a Folder… in the menu of this folder to add a whole folder."); return; }
      void receive(dropped, folder);
    },
  });
  const branch = (parent: string): ReactNode => folders.filter(folder => folder.slice(0, Math.max(0, folder.lastIndexOf("/"))) === parent).map(folder => {
    const key = `files:${folder}`, expanded = isOpen(folder), own = files.filter(file => file.folder === folder).sort((a, b) => a.name.localeCompare(b.name));
    const inner = folders.some(item => item.startsWith(`${folder}/`));
    return <div className={`tree-node explorer-package${dropFolder === folder ? " drop-target" : ""}`} key={folder} {...dropOn(folder)}>
      <button type="button" className={`tree-row${selected === key ? " active" : ""}`} aria-expanded={expanded} data-file-folder={folder}
        title={folder === FILES_FOLDER ? "Files of any type. Drop files here, or right-click to add them" : folder}
        onClick={folderClick(() => select(key), () => toggle(key))} onContextMenu={context(folder, folderCommands(folder))}
        onKeyDown={folder === FILES_FOLDER ? undefined : keys(() => setDialog({ kind: "renameFolder", folder }), () => void remove(folder, true))}>
        <TreeBox open={expanded}/>{expanded ? <FolderOpen aria-hidden="true"/> : <Folder aria-hidden="true"/>}
        <span className="explorer-item-name">{folder.slice(folder.lastIndexOf("/") + 1)}</span><small>{files.filter(file => file.folder === folder || file.folder.startsWith(`${folder}/`)).length}</small>
      </button>
      {expanded && (inner || own.length > 0 || !matches && !readOnly) && <TreeLevel>
        {branch(folder)}
        {own.map(file => { const path = filePath(file), Icon = imageType(file.name) ? FileImage : /\.(txt|csv|xml|xsl|xslt|json|ya?ml|html?|css|js|py|sql|md|properties|ini|log|edi|xsd|wsdl)$/i.test(file.name) ? FileText : FileIcon;
          return <TreeNode key={path}><button type="button" className="tree-row" data-project-file={path} title={`${fileReference(file)} · ${sizeText(fileSize(file))}`} draggable={!readOnly}
            onDragStart={event => { event.dataTransfer.setData(DRAG, JSON.stringify({ project: project.id, path })); event.dataTransfer.effectAllowed = "move"; }}
            onClick={() => setDialog({ kind: "open", file: path })} onContextMenu={context(file.name, fileCommands(file))}
            onKeyDown={keys(() => setDialog({ kind: "rename", file: path }), () => void remove(path, false))}>
            <Icon aria-hidden="true"/><span className="explorer-item-name">{file.name}</span><small>{sizeText(fileSize(file))}</small>
          </button></TreeNode>; })}
        {!inner && !own.length && <TreeNode><button type="button" className="tree-row" onClick={() => choose(folder)}>
          <Upload aria-hidden="true"/><span className="explorer-item-name">Add files…</span></button></TreeNode>}
      </TreeLevel>}
    </div>;
  });

  return <>
    {branch("")}
    <input hidden ref={filesInput} type="file" onChange={event => { const chosen = [...event.target.files || []]; event.target.value = ""; void receive(chosen, target.current.folder, target.current.replace); }}/>
    <input hidden ref={folderInput} type="file" onChange={event => { const chosen = [...event.target.files || []]; event.target.value = ""; void receive(chosen, target.current.folder); }}/>
    {menu && <ViewportMenu className="canvas-menu resource-menu" role="group" aria-label={`${menu.title} commands`} x={menu.x} y={menu.y} close={() => setMenu(null)}>
      <b>{menu.title}</b>
      {menu.commands.map(([label, detail, Icon, run, disabled]) => <button type="button" key={label} disabled={disabled} onClick={() => { setMenu(null); run(); }}>
        <Icon/><span><b>{label}</b><small>{detail}</small></span></button>)}
    </ViewportMenu>}
    {dialog && <Suspense fallback={null}><FileDialogs key={JSON.stringify(dialog)} project={project} dialog={dialog} readOnly={readOnly} onClose={() => setDialog(null)}
      onCopyPath={copyPath} onDownload={file => onDownload(new Blob([fileBytes(file)]), file.name)}
      onApply={(apply, show) => { onChange(current => apply(current) as P); if (show) reveal(show); setDialog(null); }}/></Suspense>}
  </>;
}
