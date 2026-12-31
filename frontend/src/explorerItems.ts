// Project Explorer actions that do not draw anything: filter, move, and paste between projects.
import { studioNameKey, workspaceNameConflict } from "./studioObjectName";
import { declaredProperties, propertyReferences } from "./propertyNames";

type Category = "tasks" | "resources" | "schemas";
type Item = { id: string; name: string; package_path?: string; type?: string; library_origin?: unknown };
type Workspace = Record<Category, readonly Item[]>;
const labels = { tasks: "Sub Task", resources: "connection", schemas: "schema" } as const;

/** Every word must occur somewhere in the row's text. */
export function explorerMatcher(query: string): ((...text: (string | undefined)[]) => boolean) | undefined {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return undefined;
  return (...text) => { const value = text.join(" ").toLowerCase(); return words.every(word => value.includes(word)); };
}

export function moveExplorerItem<P extends Workspace & { object_packages?: Partial<Record<Category, string[]>> }>(
  project: P, category: Category, id: string, path: string): { project: P; error: string } {
  const item = project[category].find(entry => entry.id === id && !entry.library_origin);
  if (!item || (item.package_path || "Default") === path) return { project, error: "" };
  const error = workspaceNameConflict(project, item.name, path, { category, id });
  if (error) return { project, error };
  return { error: "", project: { ...project, [category]: project[category].map(entry => entry.id === id ? { ...entry, package_path: path } : entry),
    object_packages: { ...project.object_packages, [category]: [...new Set([...(project.object_packages?.[category] || []), path])] } } };
}

/** What each id of the source project means, so a pasted item can be linked again elsewhere. */
export type PasteSource = { projectId: string; names: Record<Category, Record<string, { name: string; type?: string }>> };
export const pasteSource = (projectId: string, project: Workspace): PasteSource => ({ projectId, names: Object.fromEntries(
  (Object.keys(labels) as Category[]).map(category => [category, Object.fromEntries(project[category].map(item => [item.id, { name: item.name, type: item.type }]))])) as PasteSource["names"] });

const settingCategory = (key: string): Category | undefined => /(resource|connection|manager)_?id$/i.test(key) ? "resources"
  : /(schema|format|formatasset)_?id$/i.test(key) ? "schemas" : /^(dynamic)?task_?id$/i.test(key) ? "tasks" : undefined;

/** Ids belong to one project. Links to the object with the same name here, and clears and lists the rest. */
export function relinkPasted<T>(value: T, source: PasteSource, target: Workspace): { value: T; missing: string[] } {
  const missing = new Set<string>();
  const visit = (entry: unknown): unknown => {
    if (Array.isArray(entry)) return entry.map(visit);
    if (!entry || typeof entry !== "object") return entry;
    return Object.fromEntries(Object.entries(entry).map(([key, item]) => {
      const category = settingCategory(key), known = category && typeof item === "string" && Object.prototype.hasOwnProperty.call(source.names[category], item)
        ? source.names[category][item] : undefined;
      if (!category || !known) return [key, visit(item)];
      const found = target[category].find(other => studioNameKey(other.name) === studioNameKey(known.name) && other.type === known.type);
      if (!found) missing.add(`${labels[category]} ${known.name}`);
      return [key, found?.id || ""];
    }));
  };
  return { value: visit(value) as T, missing: [...missing] };
}

/** Copied activities as another open project can use them, and what it lacks. In their own project nothing changes. */
export function pasteInto<T extends { source?: PasteSource }>(copied: T, project: Workspace & { id: string; properties: Record<string, { key: string }[]> }): { value: T; missing: string[] } {
  const { source, ...content } = copied;
  if (!source || source.projectId === project.id) return { value: copied, missing: [] };
  const { value, missing } = relinkPasted(content, source, project), keys = declaredProperties(project.properties);
  const properties = [...new Set(propertyReferences(value, keys))].filter(key => !keys.has(key)).map(key => `property ${key}`);
  return { value: value as T, missing: [...missing, ...properties] };
}
