// Which tasks call each other, to choose a safe default target and to find calls that never end.
import { callOf, type CallMapTask } from "./callMap";
import { mcpToolTasks } from "./taskEntry";

export type LinkedTask = CallMapTask & { library_origin?: { public?: boolean } | null };
export type TaskCall = { activityId: string; activity: string; target: string };

export const taskCalls = (tasks: readonly LinkedTask[], task: LinkedTask): TaskCall[] => task.activities.flatMap(activity => {
  const targets = activity.type === "call_task" ? [callOf(tasks as LinkedTask[], activity).target]
    : mcpToolTasks(activity).map(taskId => callOf(tasks as LinkedTask[], { ...activity, config: { taskId } }).target);
  return targets.flatMap(target => target ? [{ activityId: activity.id, activity: activity.name, target: String(target.id) }] : []);
});

/** The activities that call this task, with the task each one is in. */
export const taskCallers = (tasks: readonly LinkedTask[], id: string) => tasks.flatMap(task =>
  taskCalls(tasks, task).filter(call => call.target === id).map(call => ({ ...call, task })));

function reachable(graph: Map<string, string[]>, from: string) {
  const found = new Set<string>(), waiting = [from];
  while (waiting.length) for (const next of graph.get(waiting.pop()!) || []) if (!found.has(next)) { found.add(next); waiting.push(next); }
  return found;
}

/** Sub Task for a new Call Sub Task: never the caller, a private library task, or a task that already leads back to the caller. */
export function defaultCallTarget(tasks: readonly LinkedTask[], callerId: string): string {
  const graph = new Map(tasks.map(task => [task.id, taskCalls(tasks, task).map(call => call.target)]));
  return tasks.find(task => task.kind === "subtask" && task.id !== callerId && (!task.library_origin || task.library_origin.public) &&
    !reachable(graph, task.id).has(callerId))?.id || "";
}

/** Call Sub Task activities whose target leads back to the task they are in. */
export function recursiveCalls(tasks: readonly LinkedTask[]) {
  const calls = new Map(tasks.map(task => [task.id, taskCalls(tasks, task)]));
  const graph = new Map([...calls].map(([id, list]) => [id, list.map(call => call.target)]));
  const seen = new Map<string, Set<string>>();
  return tasks.flatMap(task => (calls.get(task.id) || []).filter(call => {
    if (call.target === task.id) return true;
    if (!seen.has(call.target)) seen.set(call.target, reachable(graph, call.target));
    return seen.get(call.target)!.has(task.id);
  }).map(call => ({ taskId: task.id, activityId: call.activityId, activity: call.activity,
    target: tasks.find(item => item.id === call.target)!.name })));
}
