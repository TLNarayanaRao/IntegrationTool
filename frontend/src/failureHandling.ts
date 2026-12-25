// What happens when a system this project calls is down or refuses a call: per
// activity, the retries and where the failure goes. Follows the order of the
// runtime: the activity's own "On error" setting, its Error transition, the
// loops around it, a Catch of the task, and for a Subtask the task that calls it.
import { callOf, callMapPath, type CallMapTask } from "./callMap";
import { catchesAll } from "./catchAIHandlers";
import { supportsOutboundRetry } from "./activityResilience";
import { retrySettings } from "./resilienceScenarios";
import type { SearchLocation } from "./projectSearch";

type Config = Record<string, any>;
type Activity = { id: string; name: string; type: string; config: Config };
type Group = { id?: string; name: string; type?: string; config: Config; member_activity_ids?: string[] };
type Task = CallMapTask & { activities: Activity[]; groups?: Group[]; library_origin?: unknown;
  transitions?: { id: string; source: string; target?: string; type?: string }[] };
export type FailureProject = { tasks: Task[]; resources: { id: string; name: string; type?: string }[];
  properties: Record<string, { key: string; value: unknown }[]>; active_environment: string };
/** handled: every failure has a path. partial: only the listed fault types.
 * hidden: the task goes on as if nothing happened. unhandled: the job fails. */
export type FailureState = "handled" | "partial" | "hidden" | "unhandled";
export type FailureRow = { key: string; task: string; taskKind: string; activity: string; type: string; connection: string;
  location: SearchLocation; retries: string; state: FailureState; outcome: string };
type Outcome = { state: FailureState; outcome: string };

const names = (values: string[]) => [...new Set(values)].join(", ");

/** Activities a Catch leads to. A failure there is not caught by the same Catch again. */
function pathsAfterCatch(task: Task) {
  const next = new Map<string, string[]>();
  for (const edge of task.transitions || []) if (edge.target) next.set(edge.source, [...next.get(edge.source) || [], edge.target]);
  const reach = (starts: string[]) => {
    const seen = new Set<string>(), open = [...starts];
    while (open.length) for (const id of next.get(open.pop()!) || []) if (!seen.has(id)) { seen.add(id); open.push(id); }
    return seen;
  };
  const targets = new Set([...next.values()].flat());
  const normal = reach(task.activities.filter(item => item.type !== "catch" && !targets.has(item.id)).map(item => item.id));
  return new Map(task.activities.filter(item => item.type === "catch").map(item => [item.id, new Set([...reach([item.id])].filter(id => !normal.has(id)))]));
}

export function failureHandling(project: FailureProject): FailureRow[] {
  const values = Object.fromEntries((project.properties[project.active_environment] || []).map(item => [item.key, item.value]));
  const connections = new Map(project.resources.map(item => [item.id, item]));
  const callers = new Map<string, { task: Task; activity: Activity }[]>();
  for (const task of project.tasks) for (const activity of task.activities) {
    const target = activity.type === "call_task" ? callOf(project.tasks, activity).target as Task | undefined : undefined;
    if (target) callers.set(target.id, [...callers.get(target.id) || [], { task, activity }]);
  }
  const afterCatch = new Map(project.tasks.map(task => [task.id, pathsAfterCatch(task)]));

  // `path` holds the tasks already asked, so Subtasks that call each other end.
  const follow = (task: Task, activity: Activity, path: string[]): Outcome => {
    const action = activity.config.errorPolicy?.action;
    if (action === "continue") return { state: "hidden", outcome: "Continues with the error as its output" };
    if (action === "ignore") return { state: "hidden", outcome: "Ignored: the task continues" };
    const route = task.transitions?.find(edge => edge.source === activity.id && edge.type === "error");
    if (route) return { state: "handled", outcome: `Error path to ${task.activities.find(item => item.id === route.target)?.name || "the next step"}` };
    const partial: string[] = [];
    for (const group of task.groups || []) {
      if (!group.member_activity_ids?.includes(activity.id) || !["scope", "none", "transaction_jdbc"].includes(String(group.type))) continue;
      const handlers = Array.isArray(group.config?.faultHandlers) ? group.config.faultHandlers as Config[] : [];
      for (const handler of handlers) {
        const types = (Array.isArray(handler?.types) ? handler.types : []).map(value => String(value).trim()).filter(Boolean);
        if (types.length) { if (handler?.action === "continue") partial.push(...types); continue; }
        if (handler?.action === "continue") return { state: "handled", outcome: `Handled by the loop ${group.name}` };
        break; // the first handler without types decides
      }
    }
    for (const item of task.activities) {
      if (item.type !== "catch" || item.id === activity.id || afterCatch.get(task.id)?.get(item.id)?.has(activity.id)) continue;
      if (catchesAll(item.config)) return { state: "handled", outcome: `Caught by ${item.name}` };
      partial.push(...[item.config.errorType, item.config.errorCode].filter(Boolean).map(String));
    }
    const rest = task.kind === "subtask" ? fromCaller(task, path) : { state: "unhandled" as const, outcome: "Ends the job" };
    if (!partial.length) return rest;
    return rest.state === "handled" || rest.state === "hidden" ? { state: rest.state, outcome: `${names(partial)} is handled here. Any other failure: ${rest.outcome}` }
      : { state: "partial", outcome: `Only ${names(partial)} is handled. Any other failure ends the job` };
  };
  /** What the tasks that call this Subtask do with its failure. */
  const fromCaller = (task: Task, path: string[]): Outcome => {
    const above = (callers.get(task.id) || []).filter(item => !path.includes(item.task.id));
    if (!above.length) return { state: "unhandled", outcome: "Returned to the calling task" };
    const answers = above.map(item => ({ ...item, ...follow(item.task, item.activity, [...path, item.task.id]) }));
    const open = answers.filter(item => item.state !== "handled");
    if (!open.length) return { state: "handled", outcome: `Handled by the calling task ${names(answers.map(item => callMapPath(item.task)))}` };
    const worst = open.find(item => item.state === "unhandled") || open[0];
    return { state: worst.state, outcome: worst.state === "unhandled" ? `Not handled by the calling task ${names(open.filter(item => item.state === "unhandled").map(item => callMapPath(item.task)))}`
      : `${worst.outcome}, in ${callMapPath(worst.task)}` };
  };

  const rows: FailureRow[] = [];
  for (const task of project.tasks) {
    if (task.library_origin) continue;
    const entered = new Set((task.transitions || []).map(edge => edge.target));
    for (const activity of task.activities) {
      const operation = String(activity.config.operation || "");
      const connection = connections.get(String(activity.config.resourceId || ""));
      const outbound = supportsOutboundRetry(activity.type, operation);
      // The first activity of a task waits for work; a Confirm or Respond later on does call its system.
      if (!outbound && (!connection || !entered.has(activity.id))) continue;
      const retry = retrySettings(activity, values);
      const loop = task.groups?.find(group => group.type === "repeat_on_error" && group.member_activity_ids?.includes(activity.id));
      const count = retry.unknown && !retry.count ? "Set by an expression" : retry.count ? `${retry.count} ${retry.count === 1 ? "retry" : "retries"}` : "";
      rows.push({ key: JSON.stringify([task.id, activity.id]), task: callMapPath(task), taskKind: task.kind, activity: activity.name,
        type: [activity.type, operation].filter(Boolean).join(" · "), connection: connection?.name || "",
        location: { kind: "task", id: task.id, activityId: activity.id },
        retries: [count, loop && `loop ${loop.name} repeats it`].filter(Boolean).join(", ") || "None", ...follow(task, activity, [task.id]) });
    }
  }
  const order: FailureState[] = ["unhandled", "partial", "hidden", "handled"];
  return rows.sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state) || a.task.localeCompare(b.task));
}

export const failureStates: Record<FailureState, string> = { unhandled: "Not handled", partial: "Partly handled", hidden: "Hidden", handled: "Handled" };
