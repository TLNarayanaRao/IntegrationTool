import type { SharedVariable } from "./TaskVariablesDialog";
import type { SearchLocation } from "./projectSearch";

export const isSharedVariableActivity = (node: {type: string; config?: Record<string, any>}) => node.type === "basic" &&
  ["get_shared_variable", "set_shared_variable"].includes(node.config?.operation);

export const sharedVariableKey = (variable: SharedVariable) => variable.id || `${variable.scope}:${variable.name}`;

export function literalVariableBinding(value: unknown) {
  if (typeof value !== "string") return undefined;
  let text = value.trim();
  if (text.startsWith("__mina_constant__:") || text.startsWith('"')) {
    try {
      const decoded = JSON.parse(text.replace(/^__mina_constant__:/, ""));
      if (typeof decoded !== "string") return undefined;
      text = decoded.trim();
    } catch { return undefined; }
  } else if (text.startsWith("'") && text.endsWith("'")) {
    text = text.slice(1, -1).trim();
  } else if (["true", "false", "null"].includes(text)) {
    return undefined;
  }
  return /^[A-Za-z_][A-Za-z0-9_]*$/.test(text) ? text : undefined;
}

export function legacySharedVariableScope(config: Record<string, any>): SharedVariable["scope"] | undefined {
  if (config.sharedVariableId) return undefined;
  const scope = config.inputMappings?.scope
    ? literalVariableBinding(config.inputMappings.scope) : String(config.scope || "application");
  const normalized = scope?.toLowerCase();
  return normalized === "job" || normalized === "application" ? normalized : undefined;
}

export function sharedVariableForConfig(config: Record<string, any>, variables: SharedVariable[]) {
  if (config.sharedVariableId) return variables.find(variable => sharedVariableKey(variable) === config.sharedVariableId);
  const name = config.inputMappings?.name
    ? literalVariableBinding(config.inputMappings.name) : String(config.name || "").trim();
  const scope = legacySharedVariableScope(config);
  return variables.find(variable => variable.name === name && variable.scope === scope);
}

type UsageTask = { id: string; name: string; package_path?: string; library_origin?: unknown;
  activities: { id: string; name: string; type: string; config?: Record<string, any> }[] };
/** The Get and Set activities that use a shared variable. Library tasks keep their own values. */
export function sharedVariableUsages(tasks: UsageTask[], variables: SharedVariable[], id: string) {
  return tasks.filter(task => !task.library_origin).flatMap(task => task.activities.filter(activity => {
    const used = isSharedVariableActivity(activity) && sharedVariableForConfig(activity.config || {}, variables);
    return !!used && sharedVariableKey(used) === id;
  }).map(activity => ({
    key: JSON.stringify([task.id, activity.id]), name: activity.name, kind: "Activity",
    detail: `${task.package_path || "Default"}/${task.name} · ${activity.config?.operation === "set_shared_variable" ? "sets" : "reads"} the value`,
    location: { kind: "task", id: task.id, activityId: activity.id } as SearchLocation,
  })));
}

export function bindSharedVariableConfig(config: Record<string, any>, variable: SharedVariable) {
  const next: Record<string, any> = {...config, sharedVariableId: sharedVariableKey(variable)};
  delete next.name;
  delete next.scope;
  for (const field of ["inputMappings", "inputMappingTypes"] as const) {
    if (!next[field]) continue;
    next[field] = {...next[field]};
    delete next[field].name;
    delete next[field].scope;
    delete next[field].sharedVariableId;
  }
  return next;
}
