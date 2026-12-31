// The pop-ups of Resources > Files: name a folder or a file, move a file, and view or edit one.
import { useId, useMemo, useState } from "react";
import { ClipboardCopy, Download, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { addFiles, addFolder, base64Of, fileFolders, filePath, fileProblem, fileReference, fileSize, fileText, folderProblem, freeFileName, imageType, movePath, pathReferences, sizeText, type FilesProject, type ProjectFile } from "./resourceFiles";
import type { FilesDialog } from "./ExplorerFiles";
import "./explorer-files.css";

type Project = FilesProject & Parameters<typeof pathReferences>[0];
type Props = {
  project: Project; dialog: FilesDialog; readOnly: boolean; onClose: () => void;
  /** Applies the change and closes; `show` is a folder to open in the tree. */
  onApply: (apply: (project: Project) => Project, show?: string) => void;
  onCopyPath: (file: ProjectFile) => void; onDownload: (file: ProjectFile) => void;
};
const EDITABLE = 1024 * 1024;

function NameDialog({ project, dialog, onClose, onApply }: Props) {
  const id = useId(), forFolder = dialog.kind === "folder" || dialog.kind === "renameFolder";
  const file = "file" in dialog ? project.files?.find(item => filePath(item) === dialog.file) : undefined;
  const parent = "parent" in dialog ? dialog.parent : "folder" in dialog ? dialog.folder.slice(0, Math.max(0, dialog.folder.lastIndexOf("/"))) : file?.folder || "";
  const [name, setName] = useState(() => dialog.kind === "renameFolder" ? dialog.folder.split("/").pop()! : dialog.kind === "newFile" ? freeFileName(project, parent, "new-file.txt") : file?.name || "");
  const [destination, setDestination] = useState(parent);
  const moving = dialog.kind === "move", value = forFolder ? name.trim().replace(/\s+/g, "-") : name.trim();
  const path = moving ? `${destination}/${file?.name}` : parent ? `${parent}/${value}` : value;
  const from = dialog.kind === "renameFolder" ? dialog.folder : file ? filePath(file) : "";
  const problem = !value && !moving || path === from ? "" : moving ? fileProblem(project, destination, file!.name, file)
    : forFolder ? folderProblem(project, path, dialog.kind === "renameFolder" ? dialog.folder : undefined) : fileProblem(project, parent, value, file);
  const valid = !problem && path !== from && (moving || !!value);
  const save = () => onApply(current => from ? movePath(current, from, path, forFolder) : forFolder ? addFolder(current, path)
    : addFiles(current, [{ folder: parent, name: value, content: "" }]).project, forFolder ? path : moving ? destination : parent);
  const title = { folder: parent ? "New folder" : "New package under Resources", renameFolder: "Rename folder", newFile: "New text file", rename: "Rename file", move: "Move file", open: "" }[dialog.kind];
  return <ModalLayer className="modal-backdrop" onEscape={onClose}>
    <form className="runtime-modal rename-modal" role="dialog" aria-modal="true" aria-labelledby={id} onSubmit={event => { event.preventDefault(); if (valid) save(); }}>
      <header><b id={id}>{title}</b><button type="button" aria-label="Close" onClick={onClose}>×</button></header>
      <main>
        {parent && !moving && <small>In {parent}</small>}
        {moving ? <label>Move {file?.name} to<select autoFocus value={destination} onChange={event => setDestination(event.target.value)}>{fileFolders(project).map(folder => <option key={folder}>{folder}</option>)}</select></label>
          : <label>{forFolder ? "Folder name" : "File name"}<input autoFocus value={name} maxLength={forFolder ? 64 : 200} aria-invalid={!!problem} onFocus={event => event.target.select()} onChange={event => setName(event.target.value)}/></label>}
        {forFolder && !parent && <small>A folder beside Connections and Files, for files of any type.</small>}
        {problem && <small role="alert">{problem}</small>}
      </main>
      <footer><button type="button" onClick={onClose}>Cancel</button><button type="submit" className="primary" disabled={!valid}>{moving ? "Move" : from ? "Rename" : "Create"}</button></footer>
    </form>
  </ModalLayer>;
}

function FileDialog({ project, dialog, readOnly, onClose, onApply, onCopyPath, onDownload }: Props) {
  const id = useId(), file = project.files?.find(item => "file" in dialog && filePath(item) === dialog.file);
  const original = useMemo(() => file && fileSize(file) <= EDITABLE ? fileText(file) : undefined, [file]);
  // A text area turns CRLF into LF; write the file's own line ends back.
  const windows = !!original && /\r\n/.test(original) && !/(?<!\r)\n/.test(original);
  const shown = windows ? original!.replace(/\r\n/g, "\n") : original;
  const [text, setText] = useState(shown ?? ""), [error, setError] = useState("");
  if (!file) return null;
  const image = imageType(file.name), changed = shown !== undefined && text !== shown, editable = shown !== undefined && !(/\r/.test(shown));
  const uses = pathReferences(project, filePath(file), false);
  const close = () => { if (!changed || window.confirm(`Discard your changes to ${file.name}?`)) onClose(); };
  const save = () => {
    const next = { ...file, content: base64Of(new TextEncoder().encode(windows ? text.replace(/\n/g, "\r\n") : text)) }, result = addFiles(project, [next], true);
    if (result.error) { setError(result.error); return; }
    onApply(current => addFiles(current, [next], true).project);
  };
  return <ModalLayer className="modal-backdrop" onEscape={close}>
    <section className="runtime-modal explorer-file-dialog" role="dialog" aria-modal="true" aria-labelledby={id}>
      <header><b id={id}>{file.name}</b><button type="button" aria-label="Close" onClick={close}><X aria-hidden="true"/></button></header>
      <main>
        <div className="explorer-file-path"><code>{fileReference(file)}</code><button type="button" onClick={() => onCopyPath(file)}><ClipboardCopy aria-hidden="true"/> Copy path</button></div>
        <small>{sizeText(fileSize(file))} · Paste the path into a file path setting of an activity or connection. It works in Run, Debug, deployed packages and the Python export. {uses.length ? `Used by ${uses.slice(0, 4).map(item => item.name).join(", ")}${uses.length > 4 ? ` and ${uses.length - 4} more` : ""}.` : "Nothing uses it yet."}</small>
        {image && <div className="explorer-file-image"><img src={`data:${image};base64,${file.content}`} alt={file.name}/></div>}
        {shown !== undefined ? <textarea aria-label={`Content of ${file.name}`} spellCheck={false} value={text} readOnly={readOnly || !editable} onChange={event => { setText(event.target.value); setError(""); }}/>
          : !image && <p>This file has no text to show here. Download it to open it in its own program, and use Replace Content in its menu to update it.</p>}
        {error && <p role="alert">{error}</p>}
      </main>
      <footer><button type="button" onClick={() => onDownload(file)}><Download aria-hidden="true"/> Download</button><button type="button" onClick={close}>{changed ? "Cancel" : "Close"}</button>
        {editable && !readOnly && <button type="button" className="primary" disabled={!changed} onClick={save}>Save</button>}</footer>
    </section>
  </ModalLayer>;
}

export default function ExplorerFileDialogs(props: Props) {
  return props.dialog.kind === "open" ? <FileDialog {...props}/> : <NameDialog {...props}/>;
}
