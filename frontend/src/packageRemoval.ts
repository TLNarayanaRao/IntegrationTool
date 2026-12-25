// Remove a Project Explorer package. Its items and nested packages move up one level.
import { workspaceNameConflict, type NamedPackageObject } from "./studioObjectName";

type Category = "tasks" | "resources" | "schemas";
type Item = NamedPackageObject & { library_origin?: unknown };
type Workspace = { tasks: Item[]; resources: Item[]; schemas: Item[]; object_packages?: Partial<Record<Category, string[]>> };
const ROOT = "Default";

export function pathAfterRemoval(path: string, removed: string): string {
  const parent = removed.slice(0, Math.max(0, removed.lastIndexOf("/")));
  if (path === removed) return parent || ROOT;
  if (!path.startsWith(removed + "/")) return path;
  const rest = path.slice(removed.length + 1);
  return parent ? `${parent}/${rest}` : rest;
}

export function removePackage<P extends Workspace>(project: P, category: Category, path: string): { project: P; moved: number; error: string } {
  if (path === ROOT) return { project, moved: 0, error: "The Default package cannot be removed." };
  const moved: Item[] = [];
  const items = project[category].map(item => {
    const folder = item.package_path || ROOT;
    // Items of an installed library keep the folder of that library.
    const next = item.library_origin ? folder : pathAfterRemoval(folder, path);
    if (next === folder) return item;
    const changed = { ...item, package_path: next };
    moved.push(changed);
    return changed;
  });
  const next = { ...project, [category]: items, object_packages: { ...project.object_packages,
    [category]: [...new Set((project.object_packages?.[category] || []).filter(item => item !== path).map(item => pathAfterRemoval(item, path)))] } } as P;
  for (const item of moved) {
    const error = workspaceNameConflict(next, item.name, item.package_path || ROOT, { category, id: item.id });
    if (error) return { project, moved: 0, error: `${path} was not removed. ${error}` };
  }
  return { project: next, moved: moved.length, error: "" };
}
