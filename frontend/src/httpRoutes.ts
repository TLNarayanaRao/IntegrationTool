// Starters that would listen on the same port, path and method. The runtime refuses to start them together.
import { starterMode } from "./taskEntry";

type Activity = { id: string; name: string; type: string; config: Record<string, any> };
type Route = { taskId: string; activityId: string; name: string };

export function duplicateHttpRoutes(tasks: readonly { id: string; name: string; library_origin?: unknown; activities: Activity[] }[],
  resources: readonly { id: string; config?: Record<string, any> }[], fill: (value: any) => any) {
  const seen = new Map<string, Route & { task: string }>();
  return tasks.flatMap(task => task.library_origin ? [] : task.activities.filter(activity => starterMode(activity) === "http").flatMap(activity => {
    const connection = resources.find(item => item.id === fill(activity.config.resourceId));
    if (!connection) return [];
    const config: Record<string, any> = { ...connection.config, ...activity.config };
    const text = (value: unknown) => String(fill(value) ?? "").trim();
    const path = "/" + [text(config.basePath), text(config.path) || "/"].map(part => part.replace(/^\/+|\/+$/g, "")).filter(Boolean).join("/");
    const methods = Array.isArray(config.methods) ? config.methods : text(config.methods || config.method || "POST").split(",");
    const server = `${text(config.host)}:${text(config.port) || 8080}`;
    for (const value of methods) {
      const method = String(value).trim().toUpperCase(), key = `${server} ${method} ${path.replace(/\{[^}]*\}/g, "{}")}`;
      if (key.includes("${")) continue;
      const previous = seen.get(key);
      if (previous) return [{ taskId: task.id, activityId: activity.id, name: activity.name, method, path, previous: `${previous.name} in ${previous.task}` }];
      seen.set(key, { taskId: task.id, activityId: activity.id, name: activity.name, task: task.name });
    }
    return [];
  }));
}
