// Per-project debugger settings kept by Studio across reloads and project
// switches: breakpoint and logpoint rules, watch expressions, and the pause on
// error choices. They are editor preferences, so they are stored for this user
// (browser storage) and never written into the project or its package.
import type { DebugBreakpointRule } from "./debugBreakpoints";

export type DebugProfile = {
  rules: DebugBreakpointRule[];
  watches: string[];
  pauseOnError: boolean;
  pauseErrorTypes: string[];
};
type Storage = Pick<globalThis.Storage, "getItem" | "setItem" | "removeItem">;

const PREFIX = "mina.debugProfile.v1:";
const RULE_LIMIT = 500;
export const defaultDebugProfile = (): DebugProfile => ({ rules: [], watches: [], pauseOnError: true, pauseErrorTypes: [] });

const text = (value: unknown, limit: number) => typeof value === "string" && value.length <= limit ? value : null;

function cleanRule(value: unknown): DebugBreakpointRule | null {
  if (!value || typeof value !== "object") return null;
  const rule = value as Record<string, unknown>;
  const taskId = text(rule.task_id, 256), activityId = text(rule.activity_id, 256);
  if (!taskId || !activityId) return null;
  const every = typeof rule.every === "number" && Number.isInteger(rule.every) && rule.every >= 1 && rule.every <= 1000000 ? rule.every : 1;
  return {
    task_id: taskId, activity_id: activityId,
    phase: rule.phase === "after" ? "after" : "before",
    mode: rule.mode === "log" ? "log" : "pause",
    condition: text(rule.condition, 4096) ?? "",
    every,
    log_expression: text(rule.log_expression, 4096) ?? "",
  };
}

/** Read a stored profile, dropping anything malformed instead of failing. */
export function parseDebugProfile(raw: string | null): DebugProfile {
  const profile = defaultDebugProfile();
  if (!raw) return profile;
  let value: unknown;
  try { value = JSON.parse(raw); } catch { return profile; }
  if (!value || typeof value !== "object") return profile;
  const saved = value as Record<string, unknown>;
  if (Array.isArray(saved.rules)) profile.rules = saved.rules.map(cleanRule).filter((rule): rule is DebugBreakpointRule => !!rule).slice(0, RULE_LIMIT);
  if (Array.isArray(saved.watches)) profile.watches = saved.watches.filter((item): item is string => typeof item === "string" && !!item.trim() && item.length <= 4096).slice(0, 200);
  if (typeof saved.pauseOnError === "boolean") profile.pauseOnError = saved.pauseOnError;
  if (Array.isArray(saved.pauseErrorTypes)) profile.pauseErrorTypes = saved.pauseErrorTypes
    .filter((item): item is string => typeof item === "string" && !!item.trim() && item.length <= 200).slice(0, 50);
  return profile;
}

export function loadDebugProfile(projectId: string, storage: Storage | undefined = globalThis.localStorage): DebugProfile {
  try { return parseDebugProfile(storage?.getItem(PREFIX + projectId) ?? null); } catch { return defaultDebugProfile(); }
}

export function saveDebugProfile(projectId: string, profile: DebugProfile, storage: Storage | undefined = globalThis.localStorage) {
  try {
    const empty = !profile.rules.length && !profile.watches.length && profile.pauseOnError && !profile.pauseErrorTypes.length;
    if (empty) storage?.removeItem(PREFIX + projectId);
    else storage?.setItem(PREFIX + projectId, JSON.stringify(profile));
  } catch { /* Storage can be full or disabled; the session keeps working without persistence. */ }
}

/** Keep rules whose task and activity still exist (activities can be deleted or renamed by id). */
export function liveRules(rules: DebugBreakpointRule[], tasks: { id: string; activities: { id: string }[] }[]) {
  const ids = new Map(tasks.map(task => [task.id, new Set(task.activities.map(activity => activity.id))]));
  return rules.filter(rule => ids.get(rule.task_id)?.has(rule.activity_id));
}

/** Parse the comma or line separated "pause only on" list typed by the user. */
export function parseErrorTypes(source: string) {
  const seen = new Set<string>();
  return source.split(/[\n,]/).map(item => item.trim()).filter(item => {
    const key = item.toLowerCase();
    if (!item || item.length > 200 || seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 50);
}
