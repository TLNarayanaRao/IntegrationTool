import { diffProjects, type VersionChange, type VersionProject } from "./projectVersions";

/** AI Build requirements this user generated before, newest first (kept on this machine, per user profile). */
const KEY = "mina.aiBuild.history";
export const AI_HISTORY_LIMIT = 20;

type Store = Pick<Storage, "getItem" | "setItem">;
const browserStore = (): Store | null => { try { return globalThis.localStorage ?? null; } catch { return null; } };

export function loadAiHistory(store: Store | null = browserStore()): string[] {
  try {
    const value: unknown = JSON.parse(store?.getItem(KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && !!item.trim()).slice(0, AI_HISTORY_LIMIT) : [];
  } catch { return []; }
}

export function rememberAiRequirement(text: string, store: Store | null = browserStore()): string[] {
  const requirement = text.trim();
  if (!requirement) return loadAiHistory(store);
  const next = [requirement, ...loadAiHistory(store).filter(item => item.trim() !== requirement)].slice(0, AI_HISTORY_LIMIT);
  try { store?.setItem(KEY, JSON.stringify(next)); } catch { /* full or blocked storage: history is optional */ }
  return next;
}

export const historyLabel = (text: string, width = 90) => {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length > width ? `${line.slice(0, width - 1)}…` : line;
};

/** What applying an AI draft changes in the open project, for review before Apply. */
export function aiDraftChanges(current: VersionProject, draft: VersionProject) {
  const changes = diffProjects(current, draft).filter(change => change.kind !== "Project setting");
  const count = (kind: VersionChange["change"]) => changes.filter(change => change.change === kind).length;
  return { changes, added: count("added"), changed: count("changed"), removed: count("removed") };
}
