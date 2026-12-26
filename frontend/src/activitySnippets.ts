// Reusable activity snippets: a saved selection of activities with their
// internal transitions and groups, kept for this Studio user (browser storage)
// and inserted into any task with new ids and remapped references.
export type SnippetActivity = { id: string; name: string; type: string; config: Record<string, unknown>; position: { x: number; y: number }; [key: string]: unknown };
export type SnippetTransition = { id: string; source: string; target: string; condition?: unknown; [key: string]: unknown };
export type SnippetGroup = { id: string; member_activity_ids?: string[]; [key: string]: unknown };
export type ActivitySnippet = {
  id: string; name: string; description: string; createdAt: string;
  activities: SnippetActivity[]; transitions: SnippetTransition[]; groups: SnippetGroup[];
};
type Storage = Pick<globalThis.Storage, "getItem" | "setItem">;

const KEY = "mina.activitySnippets.v1";
export const SNIPPET_LIMIT = 50;
export const SNIPPET_BYTES = 512 * 1024;

export function loadSnippets(storage: Storage | undefined = globalThis.localStorage): ActivitySnippet[] {
  try {
    const value: unknown = JSON.parse(storage?.getItem(KEY) || "[]");
    return Array.isArray(value) ? value.filter((item): item is ActivitySnippet => !!item && typeof item === "object"
      && typeof item.id === "string" && typeof item.name === "string" && Array.isArray(item.activities) && item.activities.length > 0
      && Array.isArray(item.transitions)) .map(item => ({ ...item, groups: Array.isArray(item.groups) ? item.groups : [], description: String(item.description || "") })) : [];
  } catch { return []; }
}

function store(snippets: ActivitySnippet[], storage: Storage | undefined) {
  try { storage?.setItem(KEY, JSON.stringify(snippets)); }
  catch { throw new Error("Studio storage is full. Delete a snippet and try again."); }
}

/** Save (or replace by name) a snippet. Throws a user-facing error when it cannot be saved. */
export function saveSnippet(name: string, description: string, selection: Pick<ActivitySnippet, "activities" | "transitions" | "groups">,
  storage: Storage | undefined = globalThis.localStorage, now = new Date()): ActivitySnippet {
  const clean = name.trim().slice(0, 120);
  if (!clean) throw new Error("Name the snippet.");
  if (!selection.activities.length) throw new Error("Select one or more activities to save as a snippet.");
  const snippet: ActivitySnippet = { id: `snippet-${now.getTime().toString(36)}-${Math.random().toString(36).slice(2, 8)}`, name: clean,
    description: description.trim().slice(0, 500), createdAt: now.toISOString(), ...structuredClone(selection) };
  if (JSON.stringify(snippet).length > SNIPPET_BYTES) throw new Error("This selection is too large to save as a snippet (512 KB limit).");
  const others = loadSnippets(storage).filter(item => item.name.toLowerCase() !== clean.toLowerCase());
  if (others.length >= SNIPPET_LIMIT) throw new Error(`Keep up to ${SNIPPET_LIMIT} snippets. Delete one before saving another.`);
  store([snippet, ...others], storage);
  return snippet;
}

export function deleteSnippet(id: string, storage: Storage | undefined = globalThis.localStorage) {
  store(loadSnippets(storage).filter(item => item.id !== id), storage);
}

const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const CONSTANT = "__mina_constant__:";
// tasks.Other.activities.Read is an activity of another task and keeps its name.
const OTHER_TASK = `(?<!tasks(?:\\.[^.\\s}]+|\\[[^\\]]*\\])\\.?\\[?\\s*['"]?)(?<!/)`;

/** Point references at the new ids in one pass (no chained renames): `${old.x}`, `activities.old.output`,
 * `activities["old"]` and a plain DataCompose source such as `old.id`. The forms are those Rename follows. */
export function rewriteReferences<T>(value: T, idMap: Record<string, string>): T {
  const ids = Object.keys(idMap).filter(id => id && idMap[id] !== id).sort((a, b) => b.length - a.length);
  if (!ids.length) return value;
  const names = ids.map(escapeRegExp).join("|");
  const quoted = `${OTHER_TASK}\\bactivities(?:['"]\\s*\\])?\\??\\.?\\[\\s*(?<quote>['"])(?:${names})\\k<quote>\\s*\\]`;
  const places = new RegExp(`\\$\\{[^{}]*\\}|${OTHER_TASK}\\bactivities\\.(?:${names})(?=\\.output\\b)|${quoted}`, "g");
  const inside = new RegExp(`(?<=^\\$\\{\\s*)(?:${names})(?=\\s*[.}[])|(?<=${OTHER_TASK}\\bactivities\\.)(?:${names})(?![\\w-])|${quoted}`, "g");
  const name = new RegExp(`(['"])(${names})(?=\\1)`);
  const plain = new RegExp(`^(\\s*)(${names})(?=[.[]|\\s*$)`);
  const rewrite = (text: string) => text.replace(places, place => place.replace(inside, found => idMap[found]
    ?? found.replace(name, (_match, quote: string, id: string) => quote + idMap[id])));
  const visit = (item: unknown, path: string): unknown => {
    if (typeof item === "string") {
      if (item.startsWith(CONSTANT)) return item;
      const next = rewrite(item);
      return next === item && /^\.mappings\b.*\.(source|select)$/.test(path) ? item.replace(plain, (_match, space: string, id: string) => space + idMap[id]) : next;
    }
    if (Array.isArray(item)) return item.map(child => visit(child, path));
    if (item && typeof item === "object") return Object.fromEntries(Object.entries(item).map(([key, child]) => [key, visit(child, `${path}.${key}`)]));
    return item;
  };
  return visit(value, "") as T;
}
