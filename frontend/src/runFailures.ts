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
