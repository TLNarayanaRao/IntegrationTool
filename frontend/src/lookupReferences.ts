// Where project lookup tables are used, and renaming them safely.
// A table is named by the second argument of a lookup function in an
// expression, or by the first argument of a lookup step in a mapping rule.
import type { SearchLocation } from "./projectSearch";

const OPERATIONS = new Set(["lookuptable", "requirelookup", "lookupif", "reverselookup"]);
const CONSTANT = "__mina_constant__:";
const own = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value, key);

type Activity = { id: string; name: string; config?: Record<string, any> };
export type LookupTask = {
  id: string; name: string; package_path?: string; library_origin?: { alias: string } | null;
  activities: Activity[]; groups?: { id?: string; name: string; config?: Record<string, any> }[];
  transitions?: { id: string; source: string; target?: string; condition?: unknown }[];
};
type CustomFunction = { name: string; expression?: string };
export type LookupProject = { tasks: LookupTask[]; custom_functions?: CustomFunction[] };
export type LookupUsage = { key: string; name: string; kind: string; detail: string; location: SearchLocation; library?: boolean };

/** Rewrite the table names in one expression. Quoted text and nested calls are respected. */
export function mapLookupNames(text: string, rename: (table: string) => string): string {
  if (!/lookup/i.test(text) || text.startsWith(CONSTANT)) return text;
  const stack: { call: string; argument: number }[] = [];
  let result = "", offset = 0, previous = "";
  for (const token of text.matchAll(/'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|[\w:-]+|\S/g)) {
    const value = token[0], top = stack[stack.length - 1];
    if ("([{".includes(value)) stack.push({ call: value === "(" ? previous.toLowerCase() : "", argument: 0 });
    else if (")]}".includes(value)) stack.pop();
    else if (top && value === ",") top.argument++;
    else if (top && OPERATIONS.has(top.call) && top.argument === 1 && /^['"]/.test(value)) {
      const next = rename(value.slice(1, -1));
      if (next !== value.slice(1, -1)) {
        result += text.slice(offset, token.index) + value[0] + next + value[0];
        offset = token.index + value.length;
      }
    }
    previous = value;
  }
  return result + text.slice(offset);
}

function mapValue(value: any, rename: (table: string) => string): any {
  if (typeof value === "string") return mapLookupNames(value, rename);
  if (Array.isArray(value)) {
    const next = value.map(item => mapValue(item, rename));
    return next.some((item, index) => item !== value[index]) ? next : value;
  }
  if (!value || typeof value !== "object") return value;
  const next: Record<string, any> = {};
  let changed = false;
  for (const [key, item] of Object.entries(value)) {
    // Table data and constants are never expressions.
    next[key] = key === "lookupTables" || key === "constant" ? item : mapValue(item, rename);
    if (next[key] !== item) changed = true;
  }
  if (OPERATIONS.has(String(value.name ?? "").toLowerCase()) && Array.isArray(next.args) && typeof next.args[0] === "string") {
    const table = rename(next.args[0]);
    if (table !== next.args[0]) { next.args = [table, ...next.args.slice(1)]; changed = true; }
  }
  return changed ? next : value;
}

const uses = (value: unknown, table: string) => {
  let found = false;
  mapValue(value, name => { if (name === table) found = true; return name; });
  return found;
};
// An activity's own table of the same name hides the project table.
const hidden = (activity: Activity, table: string) => own(activity.config?.lookupTables ?? {}, table);

export function lookupUsages(project: LookupProject, table: string): LookupUsage[] {
  const rows: LookupUsage[] = [];
  for (const task of project.tasks) {
    const alias = task.library_origin?.alias, path = `${task.package_path || "Default"}/${task.name}`;
    const names = new Map(task.activities.map(item => [item.id, item.name]));
    const add = (id: string, name: string, kind: string, location: SearchLocation) => rows.push({
      key: JSON.stringify([task.id, kind, id]), name, kind, detail: path,
      location: alias ? { kind: "library", alias } : location, ...(alias ? { library: true } : {}),
    });
    for (const activity of task.activities) if (!hidden(activity, table) && uses(activity.config, table))
      add(activity.id, activity.name, "Activity", { kind: "task", id: task.id, activityId: activity.id });
    for (const [index, group] of (task.groups || []).entries()) if (uses(group.config, table))
      add(group.id || String(index), group.name, "Loop", group.id ? { kind: "group", taskId: task.id, id: group.id } : { kind: "task", id: task.id });
    for (const edge of task.transitions || []) if (uses(edge.condition, table))
      add(edge.id, `${names.get(edge.source) || edge.source} → ${names.get(edge.target || "") || edge.target || ""}`, "Transition", { kind: "transition", taskId: task.id, id: edge.id });
  }
  for (const item of project.custom_functions || []) if (uses(item.expression, table))
    rows.push({ key: `function:${item.name}`, name: item.name, kind: "Custom function", detail: "Custom functions", location: { kind: "project" } });
  return rows;
}

/** Point every reference in project tasks and custom functions to the new name. Library tasks are read-only. */
export function renameLookupReferences<P extends LookupProject>(project: P, from: string, to: string): P {
  const rename = (name: string) => name === from ? to : name;
  return {
    ...project,
    tasks: project.tasks.map(task => {
      if (task.library_origin) return task;
      const activities = task.activities.map(activity => {
        const config = hidden(activity, from) ? activity.config : mapValue(activity.config, rename);
        return config === activity.config ? activity : { ...activity, config };
      });
      const groups = task.groups?.map(group => {
        const config = mapValue(group.config, rename);
        return config === group.config ? group : { ...group, config };
      });
      const transitions = task.transitions?.map(edge => {
        const condition = mapValue(edge.condition, rename);
        return condition === edge.condition ? edge : { ...edge, condition };
      });
      const same = activities.every((item, index) => item === task.activities[index]) &&
        !groups?.some((item, index) => item !== task.groups![index]) && !transitions?.some((item, index) => item !== task.transitions![index]);
      return same ? task : { ...task, activities, ...(groups ? { groups } : {}), ...(transitions ? { transitions } : {}) };
    }),
    ...(project.custom_functions ? { custom_functions: project.custom_functions.map(item => {
      const expression = mapValue(item.expression, rename);
      return expression === item.expression ? item : { ...item, expression };
    }) } : {}),
  };
}
