import { activityReferenceName } from "./studioObjectName";

/** Follow a mapping back to the activity and field that supply its value. */
export type TraceSource = {
  activity: { id: string; name: string; type?: string };
  distance: number;
  fields: { key: string }[];
  reference?: string;
  /** `last` is certainly this activity: one ordinary transition, same groups. */
  certain?: boolean;
  /** Start only: the input fields it passes on unchanged; null means all of them. */
  passes?: string[] | null;
  /** Start only: the fields listed under Task input; empty when the task declares no input structure. */
  inputFields?: { key: string }[];
  /** Start only: the Data panel lists the task input under this activity and nowhere else. */
  isTaskInput?: boolean;
};

const REFERENCE = /\$\{([^{}]+)\}/g;
const referenceOf = (source: TraceSource) => source.reference || activityReferenceName(source.activity.name);
const split = (path: string): [string, string] => {
  const root = path.split(/[.[]/, 1)[0];
  return [root, path.slice(root.length)];
};
/** Array positions are not part of a schema path. */
const fieldPath = (rest: string) => rest.replace(/\[(?:-?\d+|\*)\]/g, "").split(".").filter(part => part && !/^\d+$/.test(part)).join(".");
const holds = (source: TraceSource, field: string) => !field || source.fields.some(item => item.key === field || item.key.startsWith(field + "."));

/** Start hands this input field on unchanged. */
const passesOn = (start: TraceSource, rest: string) => {
  const field = rest.startsWith(".") ? rest.slice(1).split(/[.[]/, 1)[0] : "";
  return !!field && (start.passes === null || !!start.passes?.includes(field));
};

/** Paths written from the loop's current item: ./sku, current()/customer/name, current-group()/total. */
const RELATIVE = /(?:current\(\)|current-element\(\)|current-group\(\)|(?<![\w.)\]/@*])\.)\/([\p{L}\p{M}\p{So}\u200d_@#][\p{L}\p{M}\p{So}\u200d\p{N}_:-]*(?:\/[\p{L}\p{M}\p{So}\u200d_@#][\p{L}\p{M}\p{So}\u200d\p{N}_:-]*)*)(?![\p{L}\p{M}\p{So}\u200d\p{N}_:-]*\()/gu;

/** Every `${...}` value a mapping reads, without the ones used only in conditions.
 * With the loop's own source, fields written relative to its current item are included. */
export function mappingReferences(value: any, scope?: any): string[] {
  const found = new Set<string>();
  const base = typeof scope === "string" ? scope.match(/^\$\{([^{}]+)\}$/)?.[1] : undefined;
  const visit = (item: any) => {
    if (typeof item === "string") {
      for (const match of item.matchAll(REFERENCE)) found.add(match[0]);
      if (base) for (const match of item.replace(/"[^"]*"|'[^']*'/g, '""').matchAll(RELATIVE)) found.add(`\${${base}.${match[1].replace(/\//g, ".")}}`);
    }
    else if (Array.isArray(item)) item.forEach(visit);
    else if (item && typeof item === "object") {
      if (item.$rule || item.operator || "target" in item) {
        if (item.whens?.length) item.whens.forEach((branch: any) => visit(branch.source));
        else visit(item.select || item.source);
        visit(item.otherwise);
      } else Object.values(item).forEach(visit);
    }
  };
  visit(value);
  return [...found];
}

/** The same value written as the Data panel writes it. `last` can have several candidates. */
export function traceExpression(expression: string, sources: TraceSource[]): string[] {
  const path = expression.match(/^\$\{([^{}]+)\}$/)?.[1];
  if (!path) return [];
  const [root, rest] = split(path);
  if (root === "last") {
    const field = fieldPath(rest), previous = sources.filter(source => source.distance === 1);
    return (previous.length > 1 ? previous.filter(source => holds(source, field)) : previous).map(source => `\${${referenceOf(source)}${rest}}`);
  }
  const legacy = path.match(/^activities\.([^.]+)\.output(.*)$/);
  if (legacy) {
    const source = sources.find(item => item.activity.id === legacy[1] || referenceOf(item) === legacy[1]);
    return source ? [`\${${referenceOf(source)}${legacy[2]}}`] : [];
  }
  if (root === "input") {
    const start = sources.filter(source => source.isTaskInput);
    if (start.length === 1) return [`\${${referenceOf(start[0])}${rest}}`];
  }
  if (root === "input" && rest.startsWith(".")) {
    // Without a declared input, the Data panel lists the same field only under Start.
    const field = fieldPath(rest), starts = sources.filter(source => source.activity.type === "start");
    if (starts.length === 1 && passesOn(starts[0], rest) && starts[0].inputFields && !holds({ ...starts[0], fields: starts[0].inputFields }, field) && holds(starts[0], field))
      return [`\${${referenceOf(starts[0])}${rest}}`];
  }
  return [expression];
}

/** The same path without array positions, as the Data panel lists it. */
export const dataPanelPath = (expression: string) =>
  expression.slice(2, -1).replace(/\[(?:-?\d+|\*)\]/g, "").split(".").filter((part, index) => !index || !/^\d+$/.test(part)).join(".");

export type MappingLink = { target: string; source: string };

/** Every source-to-target pair of one mapped field, or of one field in the Data panel. */
export function connectedMappings(at: { target?: string; expression?: string }, mappings: Record<string, string[]>, inherited: Record<string, string>, sources: TraceSource[]): MappingLink[] {
  const links = [...Object.entries(mappings || {}), ...Object.entries(inherited || {}).map(([target, value]): [string, string[]] => [target, [value]])]
    .filter(([target]) => at.target === undefined || target === at.target)
    .flatMap(([target, values]) => values.flatMap(value => traceExpression(value, sources)).map(source => ({ target, source })));
  const wanted = at.expression && dataPanelPath(at.expression);
  return links.filter((link, index) => (!wanted || dataPanelPath(link.source) === wanted) &&
    links.findIndex(other => other.target === link.target && other.source === link.source) === index);
}

/** Say in words where an indirect reference comes from. Exact activity names need no caption. */
export function mappingOrigin(value: any, sources: TraceSource[], taskInput = "task input", scope?: any): string {
  const references = mappingReferences(value, scope);
  if (references.length !== 1) return "";
  const [root, rest] = split(references[0].slice(2, -1));
  if (root === "input") return [taskInput, fieldPath(rest)].filter(Boolean).join(" › ");
  if (root !== "last" && root !== "activities" && mappingReferences(value).length) return "";
  return traceExpression(references[0], sources).map(item => {
    const [name, field] = split(item.slice(2, -1));
    return [name, fieldPath(field)].filter(Boolean).join(" › ");
  }).join(" or ");
}

/**
 * The value a child field receives when its parent structure is copied whole.
 * `missing` is set when the source structure is known and does not have the field.
 */
export function inheritedMapping(parent: string, expression: any, child: string, sources: TraceSource[], inputFields: { key: string }[] = []) {
  const base = typeof expression === "string" ? expression.match(/^\$\{([^{}]+)\}$/)?.[1] : undefined;
  if (!base) return undefined;
  const tail = child.slice(parent.length + 1);
  const inherited = `\${${base}.${tail}}`;
  const [root, rest] = split(traceExpression(`\${${base}}`, sources)[0]?.slice(2, -1) || base);
  const fields = root === "input" ? inputFields : sources.find(source => referenceOf(source) === root)?.fields || [];
  const prefix = fieldPath(rest), under = prefix ? prefix + "." : "";
  const known = fields.filter(field => field.key.startsWith(under) && field.key !== prefix);
  const wanted = under + tail;
  return { expression: inherited, missing: known.length > 0 && !known.some(field => field.key === wanted || field.key.startsWith(wanted + ".")) };
}

/** Replace `last` and pass-through task input with the activity's own name, where that is certain. */
export function preciseMappings<T>(value: T, sources: TraceSource[]): T {
  const previous = sources.filter(source => source.distance === 1);
  const last = previous.length === 1 && previous[0].certain ? referenceOf(previous[0]) : "";
  const starts = sources.filter(source => source.activity.type === "start");
  const start = starts.length === 1 && starts[0].passes !== undefined ? starts[0] : undefined;
  const visit = (item: any): any => {
    if (typeof item === "string") {
      if (!item.includes("${")) return item;
      return item.replace(REFERENCE, (whole, path) => {
        const [root, rest] = split(path);
        if (root === "last" && last) return `\${${last}${rest}}`;
        return start && root === "input" && passesOn(start, rest) ? `\${${referenceOf(start)}${rest}}` : whole;
      });
    }
    if (Array.isArray(item)) {
      const next = item.map(visit);
      return next.some((entry, index) => entry !== item[index]) ? next : item;
    }
    if (item && typeof item === "object") {
      const next = Object.fromEntries(Object.entries(item).map(([key, entry]) => [key, visit(entry)]));
      return Object.keys(next).some(key => next[key] !== item[key]) ? next : item;
    }
    return item;
  };
  return visit(value);
}

/** The functions a mapping applies to its value, in order, such as "trim, then upperCase". */
export function mappingSteps(rule: any): string {
  return (Array.isArray(rule?.functions) ? rule.functions : []).map((step: any) => {
    const name = typeof step === "string" ? step : step?.name;
    const args = (step?.args || []).map((arg: any) => arg && typeof arg === "object" ? "…" : JSON.stringify(arg));
    return name && args.length ? `${name}(${args.join(", ")})` : name;
  }).filter(Boolean).join(", then ");
}

/** How many mappings `preciseMappings` would change. */
export function impreciseMappingCount(mappings: any, sources: TraceSource[]): number {
  const entries = Array.isArray(mappings) ? mappings : Object.values(mappings || {});
  return entries.filter(entry => preciseMappings(entry, sources) !== entry).length;
}

/** What `last` and `input` mean for one activity, read from the task's transitions. */
export function sourceCertainty(node: any, source: any, task: any): Pick<TraceSource, "certain" | "passes"> {
  const incoming = (task?.transitions || []).filter((edge: any) => edge.target === node?.id);
  const groups = (id: string) => (task?.groups || []).filter((group: any) => group.member_activity_ids?.includes(id)).map((group: any) => group.id).sort().join("|");
  const certain = incoming.length === 1 && incoming[0].source === source.id && source.type !== "catch" &&
    incoming[0].type !== "error" && groups(source.id) === groups(node.id);
  if (source.type !== "start") return { certain };
  const mappings = Object.entries(source.config?.inputMappings || {});
  // A lone payload mapping supplies the whole output, so ${input} there passes everything on.
  if (mappings.length === 1 && mappings[0][0] === "payload" && mappings[0][1] === "${input}") return { certain, passes: null };
  return { certain, passes: mappings.length ? mappings.filter(([key, value]) => value === `\${input.${key}}`).map(([key]) => key) : null };
}

/** Call activities that supply this task's input, such as "Main › Filters". */
export function taskInputCallers(task: any, tasks: any[] = []): string {
  if (!task) return "task input";
  const callers = tasks.flatMap(item => (item.activities || [])
    .filter((activity: any) => activity.type === "call_task" && [task.id, task.name].includes(activity.config?.taskId))
    .map((activity: any) => `${item.name} › ${activity.name}`));
  return callers.length === 1 ? callers[0] : callers.length ? `task input (${callers.length} callers)` : "task input";
}
