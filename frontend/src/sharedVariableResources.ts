import type { SharedVariable } from "./TaskVariablesDialog";

export const isSharedVariableActivity = (node: {type: string; config?: Record<string, any>}) => node.type === "basic" &&
  ["get_shared_variable", "set_shared_variable"].includes(node.config?.operation);

export const sharedVariableKey = (variable: SharedVariable) => variable.id || `${variable.scope}:${variable.name}`;

export function sharedVariableForConfig(config: Record<string, any>, variables: SharedVariable[]) {
  if (config.sharedVariableId) return variables.find(variable => sharedVariableKey(variable) === config.sharedVariableId);
  if (config.inputMappings?.name || config.inputMappings?.scope) return undefined;
  const name = String(config.name || "").trim();
  const scope = String(config.scope || "application").toLowerCase();
  return variables.find(variable => variable.name === name && variable.scope === scope);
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
