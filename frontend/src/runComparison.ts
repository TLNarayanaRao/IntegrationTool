// Compare two recorded executions activity by activity: outcome, invocation
// count, total duration and (when both runs saved outputs) the last output.
export type ComparablePathEvent = {
  kind: string; taskId?: string; taskName?: string; activityId?: string; activityName?: string; outcome?: string; durationMs?: number;
};
export type OutputEntry = { output?: unknown; truncated?: boolean; bytes?: number; preview?: string };
export type ComparableExecution = {
  id: string; taskName: string; status: string; startedAt: string; path: ComparablePathEvent[];
  outputs?: { activities: Record<string, OutputEntry>; omitted: number };
};
export type ActivityRun = { outcome: string; count: number; durationMs: number };
export type OutputState = "same" | "different" | "only-left" | "only-right" | "unavailable";
export type ComparisonRow = {
  key: string; taskId: string; activityId: string; taskName: string; activityName: string;
  left?: ActivityRun; right?: ActivityRun; durationDeltaMs?: number;
  output: OutputState; leftOutput?: OutputEntry; rightOutput?: OutputEntry; changedPaths: string[];
};

const ACTIVITY_OUTCOMES = new Set(["completed", "failed", "mocked", "received"]);

export function activityRuns(path: ComparablePathEvent[]) {
  const runs = new Map<string, ActivityRun & { taskId: string; activityId: string; taskName: string; activityName: string }>();
  for (const event of path) {
    if (event.kind !== "activity" || !event.taskId || !event.activityId || !ACTIVITY_OUTCOMES.has(event.outcome || "")) continue;
    const key = JSON.stringify([event.taskId, event.activityId]);
    const row = runs.get(key) || { taskId: event.taskId, activityId: event.activityId, taskName: event.taskName || event.taskId,
      activityName: event.activityName || event.activityId, outcome: "", count: 0, durationMs: 0 };
    row.count++;
    row.outcome = event.outcome || row.outcome;
    if (typeof event.durationMs === "number") row.durationMs += event.durationMs;
    runs.set(key, row);
  }
  return runs;
}

const canonical = (value: unknown): string => JSON.stringify(value, (_key, item) =>
  item && typeof item === "object" && !Array.isArray(item) ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)) : item);
const pointer = (path: string, key: string | number) => `${path}/${String(key).replace(/~/g, "~0").replace(/\//g, "~1")}`;

/** JSON Pointers of values that differ between two documents (up to `limit`). */
export function changedPaths(left: unknown, right: unknown, limit = 50, path = "", out: string[] = []): string[] {
  if (out.length >= limit) return out;
  const bothObjects = left && right && typeof left === "object" && typeof right === "object" && Array.isArray(left) === Array.isArray(right);
  if (!bothObjects) {
    if (canonical(left) !== canonical(right)) out.push(path || "/");
    return out;
  }
  const keys = Array.isArray(left)
    ? Array.from({ length: Math.max(left.length, (right as unknown[]).length) }, (_, index) => index)
    : [...new Set([...Object.keys(left as object), ...Object.keys(right as object)])].sort();
  for (const key of keys) {
    const a = (left as Record<string | number, unknown>)[key], b = (right as Record<string | number, unknown>)[key];
    const inA = Array.isArray(left) ? (key as number) < left.length : Object.prototype.hasOwnProperty.call(left, key);
    const inB = Array.isArray(right) ? (key as number) < (right as unknown[]).length : Object.prototype.hasOwnProperty.call(right, key);
    if (inA !== inB) out.push(pointer(path, key));
    else changedPaths(a, b, limit, pointer(path, key), out);
    if (out.length >= limit) break;
  }
  return out;
}

function outputState(left?: OutputEntry, right?: OutputEntry, leftSaved = false, rightSaved = false): OutputState {
  if (!leftSaved || !rightSaved) return "unavailable";
  if (!left && !right) return "unavailable";
  if (!left) return "only-right";
  if (!right) return "only-left";
  if (left.truncated || right.truncated) {
    return left.preview !== undefined && left.preview === right.preview && left.bytes === right.bytes ? "same" : "different";
  }
  return canonical(left.output) === canonical(right.output) ? "same" : "different";
}

export function compareExecutions(left: ComparableExecution, right: ComparableExecution): ComparisonRow[] {
  const leftRuns = activityRuns(left.path), rightRuns = activityRuns(right.path);
  const keys = [...new Set([...leftRuns.keys(), ...rightRuns.keys(),
    ...Object.keys(left.outputs?.activities || {}), ...Object.keys(right.outputs?.activities || {})])];
  return keys.map(key => {
    const [taskId, activityId] = JSON.parse(key) as [string, string];
    const a = leftRuns.get(key), b = rightRuns.get(key);
    const leftOutput = left.outputs?.activities[key], rightOutput = right.outputs?.activities[key];
    const output = outputState(leftOutput, rightOutput, !!left.outputs, !!right.outputs);
    return {
      key, taskId, activityId, taskName: a?.taskName || b?.taskName || taskId, activityName: a?.activityName || b?.activityName || activityId,
      left: a && { outcome: a.outcome, count: a.count, durationMs: a.durationMs },
      right: b && { outcome: b.outcome, count: b.count, durationMs: b.durationMs },
      durationDeltaMs: a && b ? b.durationMs - a.durationMs : undefined,
      output, leftOutput, rightOutput,
      changedPaths: output === "different" && leftOutput && rightOutput && !leftOutput.truncated && !rightOutput.truncated
        ? changedPaths(leftOutput.output, rightOutput.output) : [],
    };
  });
}

/** A row is interesting when its outcome, invocation count or output differs between the runs. */
export function rowDiffers(row: ComparisonRow) {
  return !row.left || !row.right || row.left.outcome !== row.right.outcome || row.left.count !== row.right.count
    || row.output === "different" || row.output === "only-left" || row.output === "only-right";
}
