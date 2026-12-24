import { useState } from "react";
import ModalLayer from "./ModalLayer";

export type ProjectSource = "mpackage" | "mpkg" | "zip" | "json" | "folder" | "mlib";

const importChoices: [ProjectSource, string, string][] = [
  ["mpackage", ".mpackage", "Complete MINA project package"],
  ["mpkg", ".mpkg", "MINA deployment package"],
  ["zip", "ZIP", "MINA package or compatible process archive"],
  ["json", "JSON", "Project JSON descriptor"],
  ["folder", "Structured project folder", "Folder containing project.json and project content"],
];
const exportChoices: [ProjectSource, string, string][] = [
  ["mpackage", ".mpackage", "Export complete MINA project package"],
  ["mpkg", ".mpkg", "Export deployment package"],
  ["zip", "ZIP", "ZIP project archive"],
  ["json", "JSON", "Project JSON descriptor"],
  ["folder", "Structured project folder", "Folder containing project.json and project content"],
];
const libraryChoice: [ProjectSource, string, string] = ["mlib", "Integration Library (.mlib)", "Load reusable subtasks, connections and schemas into the library catalog"];

/** Asks which kind of project (or library) to open or export, before any file window appears. */
export default function ProjectSourceDialog({ onClose, onFile, onFolder, onLibrary, title = "Open or import a MINA project", actionLabel = "Browse", exportMode = false }: {
  onClose: () => void; onFile: (source: ProjectSource) => void; onFolder: () => void; onLibrary?: () => void;
  title?: string; actionLabel?: string; exportMode?: boolean;
}) {
  const [source, setSource] = useState<ProjectSource>("mpackage");
  const choices = exportMode ? exportChoices : onLibrary ? [...importChoices, libraryChoice] : importChoices;
  const proceed = () => source === "folder" ? onFolder() : source === "mlib" ? onLibrary?.() : onFile(source);
  return <ModalLayer className="modal-backdrop" onEscape={onClose}><div className="runtime-modal project-source-dialog" role="dialog" aria-modal="true" aria-labelledby="open-project-title">
    <header><b id="open-project-title">{title}</b><button type="button" onClick={onClose} aria-label="Close">×</button></header>
    <main><p>{exportMode ? "Select the project format to export." : "Select what you want to open, then browse for the matching file or folder."}</p>
      <div className="open-project-source-options" role="radiogroup" aria-label="Project type">{choices.map(([value, label, detail]) =>
        <label key={value}><input type="radio" name={exportMode ? "export-source" : "project-source"} checked={source === value} onChange={() => setSource(value)}/><span><b>{label}</b><small>{detail}</small></span></label>)}</div></main>
    <footer><button type="button" onClick={onClose}>Cancel</button><button type="button" className="primary" onClick={proceed}>{source === "folder" ? "Browse folder" : source === "mlib" ? "Browse library" : `${actionLabel} file`}</button></footer>
  </div></ModalLayer>;
}
