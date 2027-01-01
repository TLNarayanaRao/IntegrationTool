// Project-wide find and replace over configured text: activity, group and
// connection settings, mappings, transition conditions, tracked fields, task variable initial
// text and non-production property values. Secret-looking settings, password
// properties, mapping constants, selected connections/schemas/tasks (ids), an activity's
// built-in operation, stored documents/samples and library objects
// are never searched or changed. Pure functions: callers apply the returned
// project as one undoable change.
import { studioEnvironmentEnabled } from "./studioObjectName";

type Config = Record<string, unknown>;
type Activity = { id: string; name: string; config: Config; [key: string]: unknown };
type Group = { id?: string; name: string; config: Config; [key: string]: unknown };
type Edge = { id: string; source: string; target?: string; condition?: unknown; [key: string]: unknown };
type Variable = { name: string; value?: unknown; [key: string]: unknown };
type Task = { id: string; name: string; package_path?: string; library_origin?: unknown; activities: Activity[];
  groups?: Group[]; transitions: Edge[]; task_variables?: Variable[]; tracked_fields?: Config[]; [key: string]: unknown };
type Asset = { id: string; name: string; package_path?: string; library_origin?: unknown; config?: Config; [key: string]: unknown };
type Property = { key: string; value: unknown; data_type?: string; [key: string]: unknown };
export type ReplaceProject = { tasks: Task[]; resources: Asset[]; properties: Record<string, Property[]>; [key: string]: unknown };

export type ReplaceLocation =
  | { kind: "task"; id: string; activityId?: string }
  | { kind: "resource"; id: string }
  | { kind: "property"; key: string; environment: string }
  | { kind: "transition"; taskId: string; id: string }
  | { kind: "group"; taskId: string; id: string };
export type ReplaceMatch = { key: string; name: string; kind: string; where: string; field: string; count: number; before: string; after: string; location: ReplaceLocation };
export type ReplaceOptions = { matchCase?: boolean; wholeWord?: boolean };

const CONSTANT = "__mina_constant__:";
const DATA_KEYS = new Set(["openApiDocument", "openApiReferenceDocuments", "templateHistory", "testCases", "contractBaseline",
  "sourceSchema", "targetSchema", "targetSchemaText", "sourceSchemaText", "schemaText", "interfaceSchemaText", "sampleData", "samplePayload"]);
const SECRET_KEY = /pass(word)?|secret|token|private.?key|api.?key|credential/i;
// Settings that pick a project object by id, and the built-in operation of an activity.
// Text replaced there silently points the activity at nothing.
const SELECTOR_KEY = /(?:resource|connection|manager|schema|task|asset|format)Id$/i;
const REFERENCE = /\$\{[^{}]+\}/;
const isProduction = (environment: string) => !studioEnvironmentEnabled(environment);
const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const path = (asset: { package_path?: string; name: string }) => `${asset.package_path || "Default"}/${asset.name}`;
export const REPLACE_MATCH_LIMIT = 2000;

export function replacePattern(query: string, options: ReplaceOptions = {}) {
  if (query.length < 1) return null;
  const body = escapeRegExp(query);
  return new RegExp(options.wholeWord ? `(?<![A-Za-z0-9_])${body}(?![A-Za-z0-9_])` : body, options.matchCase ? "g" : "gi");
}

type Visit = (text: string, field: string[]) => string;

// Walk evaluated strings; returns the same object when nothing changed.
function walk(value: unknown, visit: Visit, field: string[] = [], key = ""): unknown {
  if (typeof value === "string") {
    if (value.startsWith(CONSTANT) || SECRET_KEY.test(key)) return value;
    if (field.length === 1 && key === "operation") return value;
    if ((SELECTOR_KEY.test(key) || key === "occurrenceId") && !REFERENCE.test(value)) return value;
    return visit(value, field);
  }
  if (Array.isArray(value)) {
    let changed = false;
    const next = value.map((item, index) => { const result = walk(item, visit, [...field, String(index)], key); changed ||= result !== item; return result; });
    return changed ? next : value;
  }
  if (value && typeof value === "object") {
    let changed = false;
    const next: Config = {};
    for (const [name, item] of Object.entries(value)) {
      const skip = name === "constant" || DATA_KEYS.has(name) || SECRET_KEY.test(name);
      const result = skip ? item : walk(item, visit, [...field, name], name);
      changed ||= result !== item;
      next[name] = result;
    }
    return changed ? next : value;
  }
  return value;
}

/**
 * Find matches and build the replaced project. `selected` limits the change to
 * those match keys (all matches when omitted). The project is returned
 * unchanged (same object) when nothing is replaced.
 */
export function planReplace<P extends ReplaceProject>(project: P, query: string, replacement: string, options: ReplaceOptions = {},
  selected?: ReadonlySet<string>): { matches: ReplaceMatch[]; total: number; project: P; replaced: number } {
  const pattern = replacePattern(query, options);
  const matches: ReplaceMatch[] = [];
  let total = 0, replaced = 0;
  if (!pattern) return { matches, total, project, replaced };
  const fieldLabel = (field: string[]) => field.filter(part => part !== "$occurrences").join(".") || "value";
  const scan = (owner: { name: string; kind: string; where: string; location: ReplaceLocation; scope: string }) => (text: string, field: string[]) => {
    pattern.lastIndex = 0;
    const count = text.match(pattern)?.length || 0;
    if (!count) return text;
    const key = JSON.stringify([owner.scope, field]);
    total += count;
    // A function replacement keeps "$&" and "$1" in the user's text literal.
    const after = text.replace(pattern, () => replacement);
    if (matches.length < REPLACE_MATCH_LIMIT) matches.push({ key, name: owner.name, kind: owner.kind, where: owner.where, field: fieldLabel(field),
      count, before: text, after, location: owner.location });
    if (selected && !selected.has(key)) return text;
    replaced += count;
    return after;
  };
  let changed = false;
  const tasks = project.tasks.map(task => {
    if (task.library_origin) return task;
    const where = path(task);
    const activities = task.activities.map(activity => {
      const config = walk(activity.config, scan({ name: activity.name, kind: "Activity", where, scope: `a:${task.id}:${activity.id}`,
        location: { kind: "task", id: task.id, activityId: activity.id } })) as Config;
      return config === activity.config ? activity : { ...activity, config };
    });
    const groups = task.groups?.map((group, index) => {
      const config = walk(group.config, scan({ name: group.name, kind: "Loop", where, scope: `g:${task.id}:${group.id ?? index}`,
        location: group.id ? { kind: "group", taskId: task.id, id: group.id } : { kind: "task", id: task.id } })) as Config;
      return config === group.config ? group : { ...group, config };
    });
    const names = new Map(task.activities.map(item => [item.id, item.name]));
    const transitions = task.transitions.map(edge => {
      const label = `${names.get(edge.source) || edge.source}${edge.target ? ` → ${names.get(edge.target) || edge.target}` : ""}`;
      const condition = walk(edge.condition, scan({ name: label, kind: "Transition", where, scope: `t:${task.id}:${edge.id}`,
        location: { kind: "transition", taskId: task.id, id: edge.id } }), ["condition"], "condition");
      return condition === edge.condition ? edge : { ...edge, condition };
    });
    const variables = task.task_variables?.map(variable => {
      if (typeof variable.value !== "string") return variable;
      const value = walk(variable.value, scan({ name: variable.name, kind: "Task variable", where, scope: `v:${task.id}:${variable.name}`,
        location: { kind: "task", id: task.id } }), ["initial value"], variable.name);
      return value === variable.value ? variable : { ...variable, value };
    });
    const tracked = task.tracked_fields?.map((field, index) => {
      if (typeof field.expression !== "string") return field;
      const expression = walk(field.expression, scan({ name: String(field.name || "Tracked field"), kind: "Tracked field", where, scope: `k:${task.id}:${index}`,
        location: { kind: "task", id: task.id } }), ["expression"], "expression");
      return expression === field.expression ? field : { ...field, expression };
    });
    const same = activities.every((item, index) => item === task.activities[index])
      && (groups ?? []).every((item, index) => item === task.groups?.[index])
      && transitions.every((item, index) => item === task.transitions[index])
      && (variables ?? []).every((item, index) => item === task.task_variables?.[index])
      && (tracked ?? []).every((item, index) => item === task.tracked_fields?.[index]);
    if (same) return task;
    changed = true;
    return { ...task, activities, transitions, ...(groups ? { groups } : {}), ...(variables ? { task_variables: variables } : {}), ...(tracked ? { tracked_fields: tracked } : {}) };
  });
  const resources = project.resources.map(resource => {
    if (resource.library_origin || !resource.config) return resource;
    const config = walk(resource.config, scan({ name: resource.name, kind: "Connection", where: resource.package_path || "Default",
      scope: `r:${resource.id}`, location: { kind: "resource", id: resource.id } })) as Config;
    if (config === resource.config) return resource;
    changed = true;
    return { ...resource, config };
  });
  const properties = Object.fromEntries(Object.entries(project.properties || {}).map(([environment, items]) => {
    if (isProduction(environment)) return [environment, items];
    let touched = false;
    const next = items.map(property => {
      if (property.data_type === "password" || SECRET_KEY.test(property.key) || typeof property.value !== "string") return property;
      const value = walk(property.value, scan({ name: property.key, kind: "Property value", where: `${environment}.properties`,
        scope: `p:${environment}:${property.key}`, location: { kind: "property", key: property.key, environment } }), ["value"], "value");
      if (value === property.value) return property;
      touched = true;
      return { ...property, value };
    });
    changed ||= touched;
    return [environment, touched ? next : items];
  }));
  return { matches, total, replaced, project: changed ? { ...project, tasks, resources, properties } : project };
}
