// Compare a saved project version with the project open in Studio: a
// task/activity-level change list plus a line diff of each changed object.
import type { ProjectFile } from "./resourceFiles";
type Item = { id: string; name?: string; [key: string]: unknown };
type VersionTask = Item & { activities?: Item[]; transitions?: Item[]; groups?: Item[]; library_origin?: unknown };
export type VersionProject = {
  name?: string; tasks?: VersionTask[]; resources?: Item[]; schemas?: Item[];
  properties?: Record<string, { key: string; value: unknown; data_type?: string }[]>;
  [key: string]: unknown;
};
export type VersionChange = {
  key: string; kind: "Task" | "Activity" | "Flow" | "Connection" | "Schema" | "Property" | "Project setting";
  name: string; where: string; change: "added" | "removed" | "changed"; before?: unknown; after?: unknown;
};
export type DiffLine = { type: "same" | "add" | "remove"; text: string };

// Saved by Studio as a view preference, or recomputed on load or save (`process` is
// the runtime's copy of a task): never a meaningful change.
const IGNORED_PROJECT_KEYS = new Set(["tasks", "resources", "schemas", "properties", "active_task_id", "process", "updated_at", "revision"]);
const canonical = (value: unknown): string => JSON.stringify(value ?? null, (_key, item) =>
  item && typeof item === "object" && !Array.isArray(item) ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)) : item);
const contentMark = (content: string) => { let mark = 0; for (let index = 0; index < content.length; index++) mark = Math.imul(mark ^ content.charCodeAt(index), 16777619); return (mark >>> 0).toString(16).padStart(8, "0"); };
const own = <T extends Item>(items: T[] | undefined) => (items || []).filter(item => !item.library_origin);
const SECRET = /pass(word|phrase|wd)|secret|token|credential|private.?key|api.?key/i;
const HIDDEN = "••••••";

/** A value for the screen: typed-in secrets are hidden, and `old` tells whether they changed.
 * References such as ${properties.db.password} are no secret and stay readable. */
function hideSecrets(value: unknown, old: unknown, key = "", secret = SECRET.test(key)): unknown {
  if (Array.isArray(value)) return value.map(item => hideSecrets(item, undefined, key, secret));
  if (value && typeof value === "object") {
    const previous = (old && typeof old === "object" ? old : {}) as Record<string, unknown>;
    return Object.fromEntries(Object.entries(value).map(([name, item]) => [name, hideSecrets(item, previous[name], name)]));
  }
  if (!secret || typeof value !== "string" || !value || value.includes("${")) return value;
  return typeof old === "string" && old && old !== value ? `${HIDDEN} (new value)` : HIDDEN;
}

/** The two sides of a change as text for the line-by-line view. */
export const changeTexts = (change: VersionChange): [string, string] =>
  [prettyJson(hideSecrets(change.before, undefined)), prettyJson(hideSecrets(change.after, change.before))];

const label = (item?: Item) => String(item?.name || item?.id || "");

function compareById<T extends Item>(before: T[], after: T[], visit: (key: string, change: VersionChange["change"], old?: T, next?: T) => void) {
  const old = new Map(before.map(item => [item.id, item])), next = new Map(after.map(item => [item.id, item]));
  for (const [id, item] of next) {
    const previous = old.get(id);
    if (!previous) visit(id, "added", undefined, item);
    else if (canonical(previous) !== canonical(item)) visit(id, "changed", previous, item);
  }
  for (const [id, item] of old) if (!next.has(id)) visit(id, "removed", item, undefined);
}

/** Changes that restoring `version` would make to `current` ("added" = only in the current project). */
export function diffProjects(version: VersionProject, current: VersionProject): VersionChange[] {
  const changes: VersionChange[] = [];
  const add = (change: VersionChange) => changes.push(change);
  compareById(own(version.tasks), own(current.tasks), (id, change, old, next) => {
    const task = (next || old)!;
    const where = label(task);
    if (change !== "changed") { add({ key: `task:${id}`, kind: "Task", name: where, where: "Tasks", change, before: old, after: next }); return; }
    compareById(old!.activities || [], next!.activities || [], (activityId, activityChange, a, b) => add({
      key: `activity:${id}:${activityId}`, kind: "Activity", name: label(b || a), where, change: activityChange, before: a, after: b }));
    const flow = (task?: VersionTask) => ({ transitions: task?.transitions || [], groups: task?.groups || [] });
    if (canonical(flow(old)) !== canonical(flow(next))) add({ key: `flow:${id}`, kind: "Flow", name: "Transitions and loops", where, change: "changed", before: flow(old), after: flow(next) });
    const settings = (item?: VersionTask) => Object.fromEntries(Object.entries(item || {}).filter(([key]) => !["activities", "transitions", "groups"].includes(key)));
    if (canonical(settings(old)) !== canonical(settings(next))) add({ key: `task:${id}`, kind: "Task", name: where, where: "Task settings", change: "changed", before: settings(old), after: settings(next) });
  });
  compareById(own(version.resources), own(current.resources), (id, change, old, next) => add({
    key: `resource:${id}`, kind: "Connection", name: label(next || old), where: "Connections", change, before: old, after: next }));
  compareById(own(version.schemas), own(current.schemas), (id, change, old, next) => add({
    key: `schema:${id}`, kind: "Schema", name: label(next || old), where: "Schemas", change, before: old, after: next }));
  const environments = new Set([...Object.keys(version.properties || {}), ...Object.keys(current.properties || {})]);
  for (const environment of [...environments].sort()) {
    const toItems = (items: { key: string; value: unknown; data_type?: string }[] = []) =>
      items.map(item => ({ ...item, id: item.key, name: item.key }));
    const shown = (item?: Item, old?: Item) => !item ? undefined : item.data_type === "password" || old?.data_type === "password" || SECRET.test(item.name || "")
      ? { ...item, value: hideSecrets(typeof item.value === "string" ? item.value : JSON.stringify(item.value ?? ""), typeof old?.value === "string" ? old.value : undefined, "", true) } : item;
    compareById(toItems(version.properties?.[environment]), toItems(current.properties?.[environment]), (key, change, old, next) => add({
      key: `property:${environment}:${key}`, kind: "Property", name: key, where: `${environment}.properties`, change, before: shown(old, next?.data_type === "password" ? { ...next, value: undefined } : undefined), after: shown(next, old) }));
  }
  const keys = new Set([...Object.keys(version), ...Object.keys(current)].filter(key => !IGNORED_PROJECT_KEYS.has(key)));
  // The size and a mark of the content, not megabytes of Base64.
  const shown = (key: string, value: unknown) => key !== "files" || !Array.isArray(value) ? value : (value as ProjectFile[]).map(file => { const path = `${file.folder}/${file.name}`; return { id: path, name: path, bytes: Math.floor(file.content.replace(/=+$/, "").length * 3 / 4), content: contentMark(file.content) }; });
  for (const key of [...keys].sort()) {
    if (canonical(version[key]) !== canonical(current[key])) add({ key: `project:${key}`, kind: "Project setting", name: key, where: "Project",
      change: !(key in version) ? "added" : !(key in current) ? "removed" : "changed", before: shown(key, version[key]), after: shown(key, current[key]) });
  }
  return changes;
}

/**
 * The open project with one task taken from a saved version. Connections and schemas that
 * the task uses and the project no longer has come back with it; nothing else changes.
 */
export function restoreTask(current: VersionProject, version: VersionProject, taskId: string): VersionProject {
  const task = own(version.tasks).find(item => item.id === taskId);
  if (!task) return current;
  const text = JSON.stringify(task), tasks = current.tasks || [];
  const missing = (saved: Item[] | undefined, open: Item[] | undefined) => {
    const kept = new Set((open || []).map(item => item.id));
    return [...(open || []), ...own(saved).filter(item => !kept.has(item.id) && text.includes(JSON.stringify(item.id)))];
  };
  return { ...current, resources: missing(version.resources, current.resources), schemas: missing(version.schemas, current.schemas),
    tasks: tasks.some(item => item.id === taskId) ? tasks.map(item => item.id === taskId ? task : item) : [...tasks, task] };
}

/** Line diff of two texts (longest common subsequence). Large inputs fall back to a block replace. */
export function lineDiff(before: string, after: string, limit = 4000): DiffLine[] {
  const a = before.split("\n"), b = after.split("\n");
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length, endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA--; endB--; }
  const head = a.slice(0, start).map(text => ({ type: "same" as const, text }));
  const tail = a.slice(endA).map(text => ({ type: "same" as const, text }));
  const midA = a.slice(start, endA), midB = b.slice(start, endB);
  if (midA.length * midB.length > limit * limit / 4) {
    return [...head, ...midA.map(text => ({ type: "remove" as const, text })), ...midB.map(text => ({ type: "add" as const, text })), ...tail];
  }
  const table = Array.from({ length: midA.length + 1 }, () => new Uint32Array(midB.length + 1));
  for (let i = midA.length - 1; i >= 0; i--) for (let j = midB.length - 1; j >= 0; j--)
    table[i][j] = midA[i] === midB[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
  const middle: DiffLine[] = [];
  let i = 0, j = 0;
  while (i < midA.length && j < midB.length) {
    if (midA[i] === midB[j]) { middle.push({ type: "same", text: midA[i] }); i++; j++; }
    else if (table[i + 1][j] >= table[i][j + 1]) middle.push({ type: "remove", text: midA[i++] });
    else middle.push({ type: "add", text: midB[j++] });
  }
  while (i < midA.length) middle.push({ type: "remove", text: midA[i++] });
  while (j < midB.length) middle.push({ type: "add", text: midB[j++] });
  return [...head, ...middle, ...tail];
}

/** Collapse long runs of unchanged lines to `context` lines around each change. */
export function collapseDiff(lines: DiffLine[], context = 3): (DiffLine | { type: "skip"; count: number })[] {
  const keep = lines.map(() => false);
  lines.forEach((line, index) => {
    if (line.type === "same") return;
    for (let k = Math.max(0, index - context); k <= Math.min(lines.length - 1, index + context); k++) keep[k] = true;
  });
  const out: (DiffLine | { type: "skip"; count: number })[] = [];
  let skipped = 0;
  lines.forEach((line, index) => {
    if (keep[index]) { if (skipped) out.push({ type: "skip", count: skipped }); skipped = 0; out.push(line); }
    else skipped++;
  });
  if (skipped) out.push({ type: "skip", count: skipped });
  return out;
}

export const prettyJson = (value: unknown) => value === undefined ? "" : JSON.stringify(value, null, 2);
