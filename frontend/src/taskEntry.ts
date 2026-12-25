import registry from "./starterOperations.json";

type EntryActivity = {
  type: string;
  operation?: string;
  config?: { operation?: string; aiTransportPlaceholder?: { role: "source" | "target"; protocol: string } };
};

export const starterMode = (item: EntryActivity) => {
  const operation = item.operation || item.config?.operation || "";
  const http: Record<string, readonly string[]> = registry.http;
  const continuous: Record<string, readonly string[]> = registry.continuous;
  if (item.type === "http_listener" || http[item.type]?.includes(operation)) return "http";
  if (continuous[item.type]?.includes(operation)) return item.type === "timer" ? "schedule" : "listener";
  if (item.type === "start" || item.type === "timer") return "once";
  return undefined;
};

export const isEventActivity = (item: EntryActivity) => starterMode(item) !== undefined;

export const taskEntryLabels = {
  starter: "Starter",
  subtask: "Subtask",
  unconfigured: "No start",
} as const;

export function taskEntryActivities<T extends EntryActivity & {id: string}>(activities: T[], transitions: {target: string}[] = []) {
  const incoming = new Set(transitions.map(transition => transition.target));
  const entries = activities.filter(activity => !incoming.has(activity.id));
  const external = entries.filter(activity => activity.type !== "start" && isEventActivity(activity));
  return external.length ? external : entries.filter(activity => activity.type === "start");
}

export function taskEntryMode(task: {
  kind: string;
  activities: (EntryActivity & { id: string })[];
  transitions?: { target: string }[];
}): keyof typeof taskEntryLabels {
  if (task.kind === "subtask") return "subtask";
  const entries = taskEntryActivities(task.activities, task.transitions);
  if (entries.some(activity => activity.type !== "start" || activity.config?.aiTransportPlaceholder?.role === "source")) return "starter";
  return entries.length ? "subtask" : "unconfigured";
}

/** The Subtasks an MCP Server activity offers as tools. */
export const mcpToolTasks = (activity: {type?: string; config?: Record<string, any>}): string[] => activity.type === 'basic' && activity.config?.operation === 'mcp_server'
  ? String(activity.config.mcpTools ?? '').split('\n').map(line => line.split('|')[0].trim()).filter(Boolean) : [];
