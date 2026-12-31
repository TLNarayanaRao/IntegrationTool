// Starters that would listen on the same port, path and method. The runtime refuses to start them together.
import { starterMode } from "./taskEntry";

type Activity = { id: string; name: string; type: string; config: Record<string, any> };
type Route = { taskId: string; activityId: string; name: string };

/** An MLLP listener needs its port for itself: a second MLLP Receive or an HTTP server on it cannot start. */
export function listenerPortConflicts(tasks: readonly { id: string; name: string; library_origin?: unknown; activities: Activity[] }[],
  resources: readonly { id: string; config?: Record<string, any> }[], fill: (value: any) => any) {
  const seen = new Map<string, { host: string; mllp: boolean; name: string }[]>();
  return tasks.flatMap(task => task.library_origin ? [] : task.activities.flatMap(activity => {
    const mllp = activity.type === "basic" && activity.config.operation === "mllp_receive";
    if (!mllp && starterMode(activity) !== "http") return [];
    const config: Record<string, any> = { ...resources.find(item => item.id === fill(activity.config.resourceId))?.config, ...activity.config };
    const port = String(fill(config.port) ?? "").trim() || (mllp ? "" : "8080"), host = String(fill(config.host) ?? "").trim().toLowerCase();
    if (!port || port.includes("${")) return [];
    const everywhere = (value: string) => ["", "0.0.0.0", "::", "*"].includes(value), others = seen.get(port) || [];
    const previous = others.find(item => (mllp || item.mllp) && (item.host === host || everywhere(host) || everywhere(item.host)));
    seen.set(port, [...others, { host, mllp, name: `${activity.name} in ${task.name}` }]);
    return previous ? [{ taskId: task.id, activityId: activity.id, name: activity.name, port, previous: previous.name }] : [];
  }));
}

/** SAP knows a listener by its gateway and program ID only, whatever its IDoc type or function. */
export function sapListenerConflicts(tasks: readonly { id: string; name: string; library_origin?: unknown; activities: Activity[] }[],
  resources: readonly { id: string; config?: Record<string, any> }[], fill: (value: any) => any) {
  const seen = new Map<string, string>();
  return tasks.flatMap(task => task.library_origin ? [] : task.activities.flatMap(activity => {
    const config = activity.config;
    if (activity.type !== "sap" || !(config.operation === "rfc_bapi_listener" || config.operation === "idoc_listener" && ["", "NoMessaging"].includes(config.messagingSource || ""))) return [];
    const connection = resources.find(item => item.id === fill(config.resourceId))?.config || {};
    const [program, ...gateway] = ["programId", "gatewayHost", "gatewayService"].map(name => String(fill(config[name] || connection[name] || "") ?? "").trim().toLowerCase());
    const key = program ? [program, ...gateway].join("|") : String(config.resourceId || activity.id), previous = seen.get(key);
    if (!previous) seen.set(key, `${activity.name} in ${task.name}`);
    return previous ? [{ taskId: task.id, activityId: activity.id, name: activity.name, previous }] : [];
  }));
}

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
