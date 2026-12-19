// Build Catch handler planning. Pure functions shared by Studio and its tests.
//
// The runtime (backend/app/runtime.py route_catch) tries every specific Catch
// before any Catch All, whatever the canvas order. A Catch with Catch All unset
// is a Catch All only when it has no exception type or code filter.

type CatchNode = { id: string; type: string; name: string; position: { x: number; y: number }; config: Record<string, any> };
type CatchEdge = { id: string; source: string; target: string; type?: string };
type CatchTask<N extends CatchNode = CatchNode, E extends CatchEdge = CatchEdge> = { activities: N[]; transitions: E[]; groups?: { member_activity_ids: string[] }[] };

/** The general option. Build Catch implements it as a Catch All handler. */
export const GENERAL_FAULT = "RUNTIME";

export function catchesAll(config: Record<string, any> = {}): boolean {
  const value = config.catchAll;
  if (value === undefined || value === null || value === "") return !(config.errorType || config.errorCode);
  return typeof value === "boolean" ? value : ["true", "1", "yes", "on"].includes(String(value).trim().toLowerCase());
}

const grouped = (task: CatchTask) => new Set((task.groups || []).flatMap(group => group.member_activity_ids));

/**
 * Exception types already routed by a task-level handler. Group members are
 * scope handlers for their group only, so they do not handle task faults.
 */
export function handledExceptionTypes(task: CatchTask): Set<string> {
  const members = grouped(task);
  const handled = new Set<string>();
  for (const item of task.activities) {
    if (item.type !== "catch" || members.has(item.id) || !task.transitions.some(edge => edge.source === item.id)) continue;
    if (catchesAll(item.config)) handled.add(GENERAL_FAULT);
    else if (item.config.errorType && !item.config.errorCode) handled.add(String(item.config.errorType));
  }
  return handled;
}

export type HandlerPlan<N extends CatchNode = CatchNode, E extends CatchEdge = CatchEdge> = { activities: N[]; transitions: E[]; added: string[]; first: string };

/**
 * Add a Catch â†’ Throw route for each selected exception type.
 * - Already-handled and irrelevant types are skipped, so re-running never duplicates handlers.
 * - An unconnected Catch selected on the canvas, or an orphaned Catch for the same type
 *   (its Throw was deleted), is reused instead of adding a second, unreachable Catch.
 * - RUNTIME becomes a Catch All that rethrows the caught fault unchanged.
 */
export function planExceptionHandlers<N extends CatchNode, E extends CatchEdge>(task: CatchTask<N, E>, catchActivityId: string, exceptionTypes: string[], relevant: Set<string>, helpers: {
  referenceName: (value: string) => string; uniqueName: (requested: string, used: Set<string>) => string; advanced: () => Record<string, any>;
}): HandlerPlan<N, E> | null {
  const handled = handledExceptionTypes(task);
  const selected = [...new Set(exceptionTypes.filter(type => relevant.has(type)))].filter(type => !handled.has(type))
    .sort((left, right) => Number(left === GENERAL_FAULT) - Number(right === GENERAL_FAULT));
  if (!selected.length) return null;
  const members = grouped(task);
  const connected = (id: string) => task.transitions.some(edge => edge.source === id || edge.target === id);
  const picked = task.activities.find(item => item.id === catchActivityId && item.type === "catch");
  const pickedReusable = picked && !connected(picked.id) && !members.has(picked.id) ? picked : undefined;
  const reused = new Set<string>();
  const orphanFor = (type: string) => task.activities.find(item => item.type === "catch" && !members.has(item.id) && !reused.has(item.id) &&
    item.id !== pickedReusable?.id && !task.transitions.some(edge => edge.source === item.id) && !item.config.errorCode &&
    (type === GENERAL_FAULT ? catchesAll(item.config) : !catchesAll(item.config) && item.config.errorType === type));
  const used = new Set(task.activities.map(item => item.id.toLowerCase()));
  const generated: N[] = [];
  const links: E[] = [];
  const bottom = task.activities.reduce((y, item) => Math.max(y, item.position?.y ?? 0), 120) + 145;
  selected.forEach((errorType, index) => {
    const general = errorType === GENERAL_FAULT;
    const origin = orphanFor(errorType) ?? (!reused.has(pickedReusable?.id ?? "") ? pickedReusable : undefined);
    if (origin) reused.add(origin.id);
    const label = general ? "All Faults" : errorType;
    const catchId = origin?.id ?? helpers.uniqueName(helpers.referenceName(`Catch ${label}`), used);
    const throwId = helpers.uniqueName(helpers.referenceName(`Throw ${label}`), used);
    const position = origin?.position ?? { x: 80, y: bottom + index * 145 };
    const generatedByCatchAI = `${catchId}:${errorType}`;
    generated.push({ id: catchId, name: origin?.name ?? catchId, type: "catch", position, config: {
      advanced: helpers.advanced(), ...origin?.config, operation: "catch",
      catchAll: general, errorType: general ? "" : errorType, errorCode: "", generatedByCatchAI } } as unknown as N);
    const inputMappings = Object.fromEntries(["type", "code", "message", "details", "stackTrace"].map(field =>
      [field, "${" + catchId + "." + field + "}"]));
    // A configured exception type takes precedence over the mapped type; leave it
    // empty for the Catch All so the caught fault keeps its own type.
    generated.push({ id: throwId, name: throwId, type: "throw", position: { x: position.x + 235, y: position.y },
      config: { operation: "throw", advanced: helpers.advanced(), errorType: general ? "" : errorType, generatedByCatchAI, inputMappings } } as unknown as N);
    links.push({ id: `${catchId}-to-${throwId}`, source: catchId, target: throwId, type: "success" } as E);
  });
  const activities = task.activities.filter(item => !reused.has(item.id));
  // Specific handlers precede the first Catch All for readability; the runtime does not depend on this order.
  const generalRoute = generated.slice(-2)[0]?.config.catchAll === true ? generated.slice(-2) : [];
  const specificRoutes = generated.filter(item => !generalRoute.includes(item));
  const fallback = activities.findIndex(item => item.type === "catch" && catchesAll(item.config));
  activities.splice(fallback < 0 ? activities.length : fallback, 0, ...specificRoutes);
  activities.push(...generalRoute);
  return { activities, transitions: [...task.transitions, ...links], added: selected, first: generated[0].id };
}
