// Files of any type under Resources: the Files folder and the folders the user makes beside it.
// A setting names one as project:/<folder>/<name>. backend/app/project_files.py applies the same rules.
import type { DeleteReference } from "./deleteReferences";

/** `content` is Base64. */
export type ProjectFile = { folder: string; name: string; content: string };
export type FilesProject = { files?: ProjectFile[]; file_folders?: string[] };
type ReferenceProject = FilesProject & {
  tasks: { id: string; name: string; package_path?: string; library_origin?: unknown; activities: { id: string; name: string; type?: string }[];
    transitions?: { id: string; condition?: unknown }[]; groups?: { id?: string; name: string; config?: unknown }[] }[];
  properties?: Record<string, { key: string; value: unknown }[]>;
  resources: { id: string; name: string; type?: string; package_path?: string; library_origin?: unknown }[];
};

export const FILES_FOLDER = "Files";
export const MAX_PROJECT_FILE_BYTES = 10 * 1024 * 1024, MAX_PROJECT_FILES = 1000;
const PREFIX = "project:/";
const RESERVED = new Set(["connections", "libraries", "lookuptables", "lookup-tables", "sharedvariables", "shared-variables", "taskvariables", "task-variables", "code"]);
const DEVICE = /^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$/i;
const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

export const filePath = (file: ProjectFile) => `${file.folder}/${file.name}`;
export const fileReference = (file: ProjectFile) => PREFIX + filePath(file);
export const fileSize = (file: ProjectFile) => file.content.length / 4 * 3 - (file.content.endsWith("==") ? 2 : file.content.endsWith("=") ? 1 : 0);
export const sizeText = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;

/** Every folder that exists, with the folders above it. Files always exists and comes first. */
export function fileFolders(project: FilesProject): string[] {
  const folders = new Map([[FILES_FOLDER.toLowerCase(), FILES_FOLDER]]);
  for (const folder of [...project.file_folders || [], ...(project.files || []).map(file => file.folder)])
    folder.split("/").forEach((_, index, parts) => { const path = parts.slice(0, index + 1).join("/"); if (!folders.has(path.toLowerCase())) folders.set(path.toLowerCase(), path); });
  return [...folders.values()].sort((a, b) => Number(b === FILES_FOLDER) - Number(a === FILES_FOLDER) || a.localeCompare(b));
}

/** Why a folder cannot have this path; `renaming` is the folder that gets it. */
export function folderProblem(project: FilesProject, path: string, renaming?: string): string {
  const parts = path.split("/"), name = parts[parts.length - 1];
  if (!/^[\p{L}\p{N}_-]{1,64}$/u.test(name) || DEVICE.test(name)) return "Use letters, numbers, underscores or hyphens. Spaces become hyphens.";
  if (parts.length > 17 || path.length > 1024) return "Folders can be 17 levels deep.";
  if (parts.length === 1 && RESERVED.has(name.toLowerCase())) return `${name} is a folder of Studio. Choose another name.`;
  if (renaming !== undefined && same(path, renaming)) return "";
  if (fileFolders(project).some(folder => same(folder, path)) || (project.files || []).some(file => same(filePath(file), path))) return `${name} already exists here.`;
  return "";
}

/** Why a file cannot have this name; `except` is the file that gets it. */
export function fileProblem(project: FilesProject, folder: string, name: string, except?: ProjectFile): string {
  if (!name || name === "." || name === ".." || name !== name.trim() || name.endsWith(".") || new TextEncoder().encode(name).length > 240 ||
    /[\\/:*?"<>|\u0000-\u001f\u007f]|[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/.test(name) || DEVICE.test(name.split(".")[0].trim()))
    return "Enter a file name without \\ / : * ? \" < > |.";
  const path = `${folder}/${name}`;
  if ((project.files || []).some(file => file !== except && same(filePath(file), path)) || fileFolders(project).some(item => same(item, path))) return `${name} already exists in ${folder}.`;
  return "";
}

/** A free name: report.csv, report-2.csv, … */
export function freeFileName(project: FilesProject, folder: string, name: string): string {
  const dot = name.lastIndexOf("."), stem = dot > 0 ? name.slice(0, dot) : name, extension = dot > 0 ? name.slice(dot) : "";
  let free = name;
  for (let index = 2; fileProblem(project, folder, free).includes("already exists"); index++) free = `${stem}-${index}${extension}`;
  return free;
}

const kept = <P extends FilesProject>(project: P, files: ProjectFile[], folders: string[]): P => {
  const { files: _files, file_folders: _folders, ...rest } = project, own = folders.filter(folder => folder !== FILES_FOLDER);
  return { ...rest, ...(files.length ? { files } : {}), ...(own.length ? { file_folders: own } : {}) } as P;
};

export const addFolder = <P extends FilesProject>(project: P, path: string): P => kept(project, project.files || [], [...new Set([...project.file_folders || [], path])]);

/** Adds files; one with the same name in the same folder gets the new content when `replace` is set, and a free name otherwise. */
export function addFiles<P extends FilesProject>(project: P, added: ProjectFile[], replace = false): { project: P; error: string } {
  // Looked up instead of searched: a chosen folder can bring 1,000 files.
  const files = [...project.files || []], folders = new Set(project.file_folders || []);
  const index = new Map(files.map((file, position) => [filePath(file).toLowerCase(), position])), folderPaths = new Set(fileFolders(project).map(folder => folder.toLowerCase()));
  const parents = (folder: string) => folder.toLowerCase().split("/").map((_, position, parts) => parts.slice(0, position + 1).join("/"));
  added.forEach(file => parents(file.folder).forEach(folder => folderPaths.add(folder)));
  for (const file of added) {
    const existing = replace ? index.get(filePath(file).toLowerCase()) : undefined;
    if (existing !== undefined) { files[existing] = { ...files[existing], content: file.content }; continue; }
    const clash = parents(file.folder).find(folder => index.has(folder));
    if (clash) return { project, error: `${file.name}: ${clash} is a file, so it cannot be a folder too.` };
    const dot = file.name.lastIndexOf("."), stem = dot > 0 ? file.name.slice(0, dot) : file.name, extension = dot > 0 ? file.name.slice(dot) : "";
    const taken = (name: string) => { const path = `${file.folder}/${name}`.toLowerCase(); return index.has(path) || folderPaths.has(path); };
    let name = file.name;
    for (let number = 2; taken(name); number++) name = `${stem}-${number}${extension}`;
    const error = fileProblem({}, file.folder, name);
    if (error) return { project, error: `${file.name}: ${error}` };
    index.set(`${file.folder}/${name}`.toLowerCase(), files.length);
    files.push({ ...file, name });
    folders.add(file.folder);
  }
  const next = kept(project, files, [...folders]);
  if (files.length > MAX_PROJECT_FILES) return { project, error: `A project can hold ${MAX_PROJECT_FILES} files.` };
  const total = files.reduce((sum, file) => sum + fileSize(file), 0);
  if (total > MAX_PROJECT_FILE_BYTES)
    return { project, error: `The files of a project can be ${sizeText(MAX_PROJECT_FILE_BYTES)} together; these would make ${sizeText(total)}. Keep larger files on a server and read them by path.` };
  return { project: next, error: "" };
}

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** Finds a file, or everything in a folder, in the text of a setting. */
const mention = (path: string, folder: boolean) => new RegExp(`${escaped(PREFIX + path)}${folder ? "(?=/)" : "(?=$|[\"'`,;)}\\]|\\r\\n])"}`, "gi");

/** The same value with `find` replaced; parts without a match stay the same object. */
function rewrite<T>(value: T, find: RegExp, replacement: string): T {
  if (typeof value === "string") return value.replace(find, () => replacement) as T;
  if (!value || typeof value !== "object") return value;
  if (Array.isArray(value)) { const next = value.map(item => rewrite(item, find, replacement)); return next.some((item, index) => item !== value[index]) ? next as T : value; }
  const entries = Object.entries(value), next = entries.map(([key, item]) => [key, rewrite(item, find, replacement)] as const);
  return next.some(([, item], index) => item !== entries[index][1]) ? Object.fromEntries(next) as T : value;
}

/** Renames or moves a file or a folder. Settings that name it follow. */
export function movePath<P extends FilesProject>(project: P, from: string, to: string, folder: boolean): P {
  const moved = (path: string) => folder && (path === from || path.startsWith(`${from}/`)) ? to + path.slice(from.length) : path;
  const files = (project.files || []).map(file => {
    if (folder) return moved(file.folder) === file.folder ? file : { ...file, folder: moved(file.folder) };
    return filePath(file) === from ? { ...file, folder: to.slice(0, to.lastIndexOf("/")), name: to.slice(to.lastIndexOf("/") + 1) } : file;
  });
  const { files: _files, file_folders: _folders, process: _process, ...rest } = project as P & { process?: unknown };
  const find = mention(from, folder);
  const updated = Object.fromEntries(Object.entries(rest).map(([key, value]) => [key, rewrite(value, find, PREFIX + to)]));
  // The folder a file leaves stays, also when it is empty now.
  const folders = [...new Set([...fileFolders(project).map(moved), ...(folder ? [] : [to.slice(0, to.lastIndexOf("/"))])])];
  return kept({ ...project, ...updated }, files, folders);
}

export function removePath<P extends FilesProject>(project: P, path: string, folder: boolean): P {
  const inside = (value: string) => value === path || value.startsWith(`${path}/`);
  return folder ? kept(project, (project.files || []).filter(file => !inside(file.folder)), fileFolders(project).filter(item => !inside(item)))
    : kept(project, (project.files || []).filter(file => filePath(file) !== path), fileFolders(project));
}

/** Activities, loops, transitions, connections and properties that name the file, or a file in the folder. */
export function pathReferences(project: ReferenceProject, path: string, folder: boolean): DeleteReference[] {
  const find = mention(path, folder), names = (value: unknown) => { find.lastIndex = 0; let found = false; const visit = (item: unknown): void => {
    if (found) return;
    if (typeof item === "string") { find.lastIndex = 0; found = find.test(item); }
    else if (item && typeof item === "object") Object.values(item).forEach(visit);
  }; visit(value); return found; };
  return [
    ...project.tasks.filter(task => !task.library_origin).flatMap((task): DeleteReference[] => { const detail = `${task.package_path || "Default"}/${task.name}`; return [
      ...task.activities.filter(names).map(activity => ({ key: `file:${task.id}:${activity.id}`, name: activity.name, kind: "Activity", detail,
        location: { kind: "task" as const, id: task.id, activityId: activity.id } })),
      ...(task.groups || []).filter(group => names(group.config)).map((group, index) => ({ key: `file:${task.id}:group:${group.id || index}`, name: group.name, kind: "Loop", detail,
        location: group.id ? { kind: "group" as const, taskId: task.id, id: group.id } : { kind: "task" as const, id: task.id } })),
      ...(task.transitions || []).filter(edge => names(edge.condition)).map(edge => ({ key: `file:${task.id}:transition:${edge.id}`, name: "Transition condition", kind: "Transition", detail,
        location: { kind: "transition" as const, taskId: task.id, id: edge.id } })),
    ]; }),
    ...project.resources.filter(item => !item.library_origin && names(item)).map(item => ({
      key: `file:${item.id}`, name: item.name, kind: "Connection", detail: item.package_path || "Default", location: { kind: "resource" as const, id: item.id } })),
    ...Object.entries(project.properties || {}).flatMap(([environment, items]) => items.filter(item => names(item.value)).map(item => ({
      key: `file:property:${environment}:${item.key}`, name: item.key, kind: "Property", detail: `${environment}.properties`, location: { kind: "property" as const, environment, key: item.key } }))),
  ];
}

export function fileBytes(file: ProjectFile): Uint8Array<ArrayBuffer> {
  const text = atob(file.content), bytes = new Uint8Array(text.length);
  for (let index = 0; index < text.length; index++) bytes[index] = text.charCodeAt(index);
  return bytes;
}
export function base64Of(bytes: Uint8Array): string {
  let text = "";
  for (let start = 0; start < bytes.length; start += 0x8000) text += String.fromCharCode(...bytes.subarray(start, start + 0x8000));
  return btoa(text);
}
/** The content as text, or undefined for a binary file. */
export function fileText(file: ProjectFile): string | undefined {
  const bytes = fileBytes(file);
  if (bytes.includes(0)) return undefined;
  try { return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes); } catch { return undefined; }
}
export const imageType = (name: string) => ({ png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", svg: "image/svg+xml", bmp: "image/bmp", ico: "image/x-icon" } as Record<string, string>)[name.toLowerCase().split(".").pop() || ""];

/** Files chosen or dropped by the user. A chosen folder keeps its subfolders; characters a folder cannot have become hyphens. */
export async function readChosenFiles(chosen: File[], folder: string): Promise<{ files: ProjectFile[]; error: string }> {
  if (chosen.length > MAX_PROJECT_FILES || chosen.reduce((sum, file) => sum + file.size, 0) > MAX_PROJECT_FILE_BYTES)
    return { files: [], error: `The files of a project can be ${sizeText(MAX_PROJECT_FILE_BYTES)} together, and at most ${MAX_PROJECT_FILES}. Keep larger files on a server and read them by path.` };
  try {
    return { error: "", files: await Promise.all(chosen.map(async file => ({
      folder: [folder, ...(file.webkitRelativePath || "").split("/").slice(0, -1).map(part => part.normalize("NFC").replace(/[^\p{L}\p{N}_-]+/gu, "-").slice(0, 64) || "folder")].join("/"),
      name: file.name.normalize("NFC"), content: base64Of(new Uint8Array(await file.arrayBuffer())) }))) };
  } catch (error) { return { files: [], error: `A file could not be read: ${error instanceof Error ? error.message : error}` }; }
}
