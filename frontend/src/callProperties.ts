/**
 * Optional name/value properties that a Call Sub Task sends beside the Sub Task input,
 * for example business keys. The Sub Task reads them as ${context.properties.<name>}.
 * They are stored with the other Input mappings: $properties.0.name, $properties.0.value, ...
 */
import { callOf, type CallMapTask } from "./callMap";

export const CALL_PROPERTIES = "$properties";
export const isCallPropertyPath = (path: string) => path === CALL_PROPERTIES || path.startsWith(`${CALL_PROPERTIES}.`);
export const isCallPropertyRow = (path: string) => /^\$properties\.\d+$/.test(path);

/** Positions of the properties that a call has, in order. */
export function callPropertyRows(mappings: Record<string, unknown> | undefined): number[] {
  const rows = new Set(Object.keys(mappings || {}).flatMap(key => {
    const row = /^\$properties\.(\d+)(?:\.|$)/.exec(key)?.[1];
    return row === undefined ? [] : [Number(row)];
  }));
  return [...rows].sort((left, right) => left - right);
}

/** A fixed name such as orderId or "orderId"; undefined when it is calculated at run time. */
function fixedName(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  let text = value.replace(/^__mina_constant__:/, "").trim();
  if (/^"/.test(text)) { try { text = String(JSON.parse(text)); } catch { return undefined; } }
  else if (/^'.*'$/.test(text)) text = text.slice(1, -1);
  else if (/[(){}$]/.test(text)) return undefined;
  return text || undefined;
}

type Task = Pick<CallMapTask, "id" | "name"> & Partial<CallMapTask>;
type Received = { names: string[]; /** Calls that reach this task. */ calls: number; /** False when a name is only known at run time. */ complete: boolean };
/** The properties that the project's Call Sub Task activities send to this task. */
export function receivedProperties(task: Task | undefined, tasks: readonly Task[] = [], path: readonly string[] = []): Received {
  const names = new Set<string>();
  let calls = 0, complete = true;
  if (!task || path.includes(task.id)) return { names: [], calls, complete };
  const project = tasks as CallMapTask[];
  for (const caller of project) for (const activity of caller.activities || []) {
    if (activity.type !== "call_task") continue;
    const called = callOf(project, activity);
    const isTask = called.target?.id === task.id || !called.target && [activity.config?.taskId, activity.config?.dynamicTaskId].includes(task.id);
    if (!isTask) { if (called.deferred) complete = false; continue; }
    calls++;
    const mappings = activity.config?.inputMappings || {};
    for (const row of callPropertyRows(mappings)) {
      const source = mappings[`${CALL_PROPERTIES}.${row}.name`], name = fixedName(source);
      if (name) names.add(name); else if (source) complete = false;
    }
    const whole = mappings[CALL_PROPERTIES];
    if (whole === "${context.properties}") {
      const passed = receivedProperties(caller, tasks, [...path, task.id]);
      passed.names.forEach(name => names.add(name));
      complete &&= passed.complete;
    } else if (whole) complete = false;
  }
  return { names: [...names].sort((left, right) => left.localeCompare(right)), calls, complete };
}
export const receivedPropertyNames = (task: Task | undefined, tasks: readonly Task[] = []) => receivedProperties(task, tasks).names;

/** Properties of the caller that a task reads. `whole` is set when it can read any of them;
 * `optional` names are only read with a fallback. */
export function readProperties(task: unknown) {
  const names = new Set<string>(), optional = new Set<string>();
  let whole = false;
  const visit = (value: unknown) => {
    if (typeof value === "string") {
      const guarded = /\b(?:coalesce|default|exists|if|is-?empty|not)\w*\s*\(/i.test(value);
      const rest = value.replace(/\$\{context\.properties\.([^{}]+)\}/g, (_, name) => { (guarded ? optional : names).add(name.trim()); return ""; });
      if (/context\W{1,4}properties/.test(rest)) whole = true;
    } else if (value && typeof value === "object") Object.values(value).forEach(visit);
  };
  visit(task);
  return { names: [...names], optional: [...optional], whole };
}

/**
 * True when Start hands on the task input unchanged, so ${input.x} and ${Start.x} are the same value
 * and the Data panel lists it once, under Start.
 */
export function startSuppliesTaskInput(config: any, inputFields: readonly { key: string }[] = []): boolean {
  const mappings = config?.inputMappings || {};
  if (mappings.$occurrences?.length) return false;
  const entries = Object.entries(mappings).filter(([key]) => key !== "$occurrences");
  if (!entries.length || entries.length === 1 && entries[0][0] === "payload" && entries[0][1] === "${input}") return true;
  const top = new Set(inputFields.map(field => field.key.split(".", 1)[0].replace(/\[\]$/, "")));
  return top.size > 0 && entries.every(([key, value]) => value === `\${input.${key}}`) && [...top].every(key => key in mappings);
}

/** Start mappings of an earlier version that change the input. Passing it on unchanged needs no mapping. */
export function startOverrides(config: any): [string, string][] {
  return Object.entries(config?.inputMappings || {})
    .filter(([key, value]) => key !== "$occurrences" && value !== "" && value != null &&
      !(key === "payload" && value === "${input}") && value !== `\${input.${key}}`)
    .map(([key, value]) => [key, typeof value === "string" ? value : String((value as any)?.source ?? (value as any)?.select ?? "rule")]);
}
