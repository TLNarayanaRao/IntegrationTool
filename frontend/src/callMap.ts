// Which task calls which Subtask: one tree per Starter Task, then the Subtasks no Starter reaches.
import { debugCallTarget } from "./debugTaskTree";
import { mcpToolTasks } from "./taskEntry";

type Activity = { id: string; name: string; type: string; config?: Record<string, any> };
export type CallMapTask = { id: string; name: string; kind: string; package_path?: string; activities: Activity[] };
export type CallMapRow = {
  key: string; depth: number; task?: CallMapTask;
  /** The Call Task activity, and the task it is in. */
  caller?: { taskId: string; activityId: string; name: string };
  /** recursion: the task calls itself again; repeated: its calls are listed on an earlier row. */
  note?: "recursion" | "repeated" | "missing" | "dynamic";
  detail?: string;
};

const normalized = (name: string) => name.split("/").map(part => part.normalize("NFKC").trim().replace(/\s+/g, "-").toLowerCase()).join("/");
export const callMapPath = (task: CallMapTask) => `${task.package_path || "Default"}/${task.name}`;

export function callOf(tasks: CallMapTask[], activity: Activity) {
  const found = debugCallTarget(tasks, activity);
  const requested = String(activity.config?.dynamicTaskId || activity.config?.taskId || "").trim();
  if (found.target || !requested || requested.includes("${")) return { ...found, requested, deferred: found.deferred || requested.includes("${") };
  const matches = tasks.filter(task => task.kind === "subtask" && normalized(requested.includes("/") ? callMapPath(task) : task.name) === normalized(requested));
  return { target: matches.length === 1 ? matches[0] : undefined, deferred: found.deferred, requested };
}

export function callMap(tasks: CallMapTask[]) {
  const calls = new Map(tasks.map(task => [task.id, task.activities.flatMap(activity => activity.type === "call_task" ? [{ activity, ...callOf(tasks, activity) }]
    : mcpToolTasks(activity).map(taskId => ({ activity, ...callOf(tasks, { ...activity, config: { taskId } }) })))]));
  const rows: CallMapRow[] = [], expanded = new Set<string>();
  let recursion = 0, missing = 0, dynamic = 0;
  const visit = (root: CallMapTask) => {
    // An explicit stack: a very long chain of Subtasks must not overflow the browser's.
    const stack: { row: CallMapRow; path: string[] }[] = [{ row: { key: root.id, depth: 0, task: root }, path: [] }];
    while (stack.length) {
      const { row, path } = stack.pop()!;
      rows.push(row);
      const task = row.task;
      if (!task || row.note === "missing") continue;
      if (path.includes(task.id)) { row.note = "recursion"; recursion += 1; continue; }
      const next = calls.get(task.id) || [];
      if (expanded.has(task.id)) { if (next.length && !row.note) row.note = "repeated"; continue; }
      expanded.add(task.id);
      stack.push(...next.map(({ activity, target, deferred, requested }, index) => {
        if (deferred) dynamic += 1;
        else if (!target) missing += 1;
        return { path: [...path, task.id], row: { key: `${row.key}/${index}`, depth: row.depth + 1, task: target as CallMapTask | undefined,
          caller: { taskId: task.id, activityId: activity.id, name: activity.name }, ...(deferred ? { note: "dynamic" as const } : target ? {} : { note: "missing" as const }),
          detail: deferred || !target ? requested : undefined } };
      }).reverse());
    }
  };
  tasks.filter(task => task.kind !== "subtask").forEach(visit);
  const reached = new Set(expanded);
  const called = new Set([...calls.values()].flatMap(list => list.flatMap(item => item.target ? [item.target.id] : [])));
  const firstUnreached = rows.length;
  const rest = tasks.filter(task => !reached.has(task.id));
  // Start at Subtasks nothing calls; what remains afterwards only calls itself in a circle.
  rest.filter(task => !called.has(task.id)).forEach(visit);
  rest.forEach(task => { if (!expanded.has(task.id)) visit(task); });
  return { rows, firstUnreached, unreached: rest.length, recursion, missing, dynamic };
}
