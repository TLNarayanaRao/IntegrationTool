import type { ExecutionLogEntry } from "./ExecutionLogView";

/** Activities of one task whose latest attempt failed, with the error text.
 *  A retry that later succeeds clears the mark. */
export function failedActivities(entries: ExecutionLogEntry[], taskId: string): Map<string, string> {
  const failed = new Map<string, string>();
  for (const { kind, taskId: owner, runtimeActivityId: id, message = "" } of entries) {
    if (kind !== "activity" || !id || owner !== taskId) continue;
    if (message.startsWith("Activity failed")) failed.set(id, message.replace(/^.*? in [\d.]+ ms: /, ""));
    else if (message.startsWith("Activity completed")) failed.delete(id);
  }
  return failed;
}

/** Activities of one task that completed. Activity ids belong to a task: another task may use the same ones.
 *  The log also knows the steps of parallel routes, whose outputs stay inside their route. */
export function executedActivities(entries: ExecutionLogEntry[], taskId: string): Set<string> {
  return new Set(entries.filter(({ kind, taskId: owner, runtimeActivityId, message = "" }) =>
    kind === "activity" && owner === taskId && runtimeActivityId && message.startsWith("Activity completed"))
    .map(entry => String(entry.runtimeActivityId)));
}

type TaskFlow = { id: string; groups?: any[]; transitions?: any[] };
const ROUTED_LOOPS = ["parallel_for_each", "scatter_gather", "first_successful", "async"];

/** Transitions one task followed. A loop that runs its routes separately continues
 *  as a whole, so the way out of it is not logged as a transition of its last step. */
export function executedTransitions(entries: any[], task: TaskFlow, executed: Set<string>): Set<string> {
  const followed = new Set<string>(entries.filter(entry => entry?.transitionId && entry.taskId === task.id)
    .map(entry => String(entry.transitionId)));
  for (const group of task.groups || []) {
    if (!ROUTED_LOOPS.includes(group.type)) continue;
    const members = new Set<string>(group.member_activity_ids || []);
    for (const edge of task.transitions || [])
      if (edge.type !== "error" && members.has(edge.source) && !members.has(edge.target)
        && executed.has(edge.source) && executed.has(edge.target)) followed.add(String(edge.id));
  }
  return followed;
}
