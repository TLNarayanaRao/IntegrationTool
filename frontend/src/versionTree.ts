// Turns the change list of two project versions into a tree a developer can read:
// Tasks > task > activity > what was done to it.
import type { VersionChange } from "./projectVersions";

type Dict = Record<string, unknown>;
export type TreeChange = VersionChange["change"] | "renamed";
export type VersionNode = {
  key: string; label: string; detail?: string; change?: TreeChange; actions: string[]; children: VersionNode[];
  /** The compared objects, for the line-by-line view. */
  source?: VersionChange;
};
type ActivityLabel = (activity: { type: string; config: Dict }) => string;

const SECRET = /pass(word|phrase|wd)|secret|token|credential|private|api.?key/i;
const dict = (value: unknown): Dict => value && typeof value === "object" && !Array.isArray(value) ? value as Dict : {};
const same = (a: unknown, b: unknown): boolean => {
  if (a === b) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return (a ?? null) === (b ?? null);
  return [...new Set([...Object.keys(a), ...Object.keys(b)])].every(key => same((a as Dict)[key], (b as Dict)[key]));
};
/** "maxRetryCount" and "max_retry_count" read as "Max retry count". */
export const readable = (key: string) => {
  const words = key.replace(/([a-z\d])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1).replace(/\b[A-Z][a-z]/g, text => text.toLowerCase());
};
const short = (value: unknown) => {
  const text = String(value).replace(/\s+/g, " ");
  return text.length > 60 ? `${text.slice(0, 59)}…` : text;
};
const scalar = (value: unknown) => ["string", "number", "boolean"].includes(typeof value) && value !== "";

/** One setting: its old and new value when both are short plain values that are not secret. */
function settingAction(key: string, before: unknown, after: unknown) {
  const name = readable(key);
  const empty = (value: unknown) => value === undefined || value === null || value === "";
  if (SECRET.test(key)) return `${name} changed`;
  if (empty(before)) return scalar(after) ? `${name} set to “${short(after)}”` : `${name} added`;
  if (empty(after)) return `${name} cleared`;
  return scalar(before) && scalar(after) ? `${name}: “${short(before)}” → “${short(after)}”` : `${name} changed`;
}
const changedKeys = (before: Dict, after: Dict) =>
  [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(key => !same(before[key], after[key]));

/** Added, removed and changed members of a named collection (an array, or an object keyed by name). */
function memberActions(before: unknown, after: unknown, noun: string) {
  const entries = (value: unknown) => new Map(Array.isArray(value)
    ? value.map((item, index) => { const row = dict(item); return [String(row.id ?? row.name ?? row.alias ?? row.key ?? index), { name: String(row.name ?? row.alias ?? row.key ?? row.id ?? item), item }] as const; })
    : Object.entries(dict(value)).map(([key, item]) => [key, { name: key, item }] as const));
  const old = entries(before), next = entries(after), actions: string[] = [];
  for (const [key, { name, item }] of next) {
    if (!old.has(key)) actions.push(`${noun} ${name} added`);
    else if (!same(old.get(key)!.item, item)) actions.push(`${noun} ${name} changed`);
  }
  for (const [key, { name }] of old) if (!next.has(key)) actions.push(`${noun} ${name} removed`);
  return actions;
}

function activityActions(before: Dict, after: Dict) {
  const actions: string[] = [];
  if (before.name !== after.name) actions.push(`Renamed from ${before.name}`);
  if (before.type !== after.type) actions.push("Replaced with another activity type");
  const oldConfig = dict(before.config), config = dict(after.config);
  const oldMappings = dict(oldConfig.inputMappings), mappings = dict(config.inputMappings);
  for (const field of changedKeys(oldMappings, mappings))
    actions.push(!(field in oldMappings) ? `Mapped ${field}` : !(field in mappings) ? `Removed the mapping of ${field}` : `Changed the mapping of ${field}`);
  for (const key of changedKeys(oldConfig, config)) if (key !== "inputMappings") actions.push(settingAction(key, oldConfig[key], config[key]));
  for (const key of changedKeys(before, after)) if (!["id", "name", "type", "config", "position"].includes(key)) actions.push(`${readable(key)} changed`);
  if (!same(before.position, after.position)) actions.push("Moved on the canvas");
  return actions;
}

function flowActions(before: Dict, after: Dict, renamed: Map<string, string>) {
  const rows = (value: unknown) => new Map((Array.isArray(value) ? value as Dict[] : []).map(item => [String(item.id), item]));
  const now = (id: unknown) => renamed.get(String(id)) ?? String(id);
  const route = (edge: Dict) => `${now(edge.source)} → ${now(edge.target)}`;
  const old = rows(before.transitions), next = rows(after.transitions), actions: string[] = [];
  for (const [id, edge] of next) {
    const previous = old.get(id);
    if (!previous) { actions.push(`Transition ${route(edge)} added`); continue; }
    if (route(previous) !== route(edge)) actions.push(`Transition ${route(previous)} now goes ${route(edge)}`);
    if (!same(previous.condition ?? "", edge.condition ?? "")) actions.push(`Condition of ${route(edge)} changed`);
    if (previous.type !== edge.type) actions.push(`Type of ${route(edge)} changed`);
    if (changedKeys(previous, edge).some(key => !["source", "target", "condition", "type", "bw_xpath"].includes(key))) actions.push(`Label or colour of ${route(edge)} changed`);
  }
  for (const [id, edge] of old) if (!next.has(id)) actions.push(`Transition ${route(edge)} removed`);
  const members = (value: unknown) => Array.isArray(value) ? (value as Dict[]).map(group => ({ ...group, member_activity_ids: (group.member_activity_ids as string[] || []).map(now) })) : [];
  return [...actions, ...memberActions(members(before.groups), members(after.groups), "Loop")];
}

const namedNotes = (value: unknown) => Array.isArray(value) ? (value as Dict[]).map(note => ({ ...note, name: String(note.text ?? "").trim() ? `“${short(String(note.text).trim())}”` : "(empty)" })) : [];

function taskActions(before: Dict, after: Dict) {
  return changedKeys(before, after).flatMap(key => {
    if (key === "id") return [];
    if (key === "name") return [`Renamed from ${before.name}`];
    if (key === "package_path") return [after.package_path ? `Moved to folder ${after.package_path}` : "Moved out of its folder"];
    if (key === "task_variables") return memberActions(before[key], after[key], "Task variable");
    if (key === "tracked_fields") return memberActions(before[key], after[key], "Tracked field");
    if (key === "notes") return memberActions(namedNotes(before[key]), namedNotes(after[key]), "Note");
    return [key === "kind" || key === "description" ? settingAction(key, before[key], after[key]) : `${readable(key)} changed`];
  });
}

const PROJECT_LISTS: Record<string, [label: string, noun: string]> = {
  test_suites: ["MYPYUnit tests", "Test suite"], custom_functions: ["Custom functions", "Function"], libraries: ["Integration libraries", "Library"],
  shared_variables: ["Shared variables", "Shared variable"], lookup_tables: ["Lookup tables", "Lookup table"], files: ["Files", "File"],
};
const PROJECT_NAMES: Record<string, string> = { name: "Application name", object_packages: "Folders", file_folders: "File folders", active_environment: "Selected environment" };

/** An activity's id is its name, so a rename is listed as one removal and one addition. Pair those that are otherwise the same activity. */
function pairRenames(rows: VersionChange[]) {
  const added = rows.filter(row => row.change === "added"), pairs = new Map<VersionChange, VersionChange>(), used = new Set<VersionChange>();
  for (const removed of rows.filter(row => row.change === "removed")) {
    const old = dict(removed.before);
    const match = added.filter(row => !used.has(row) && dict(row.after).type === old.type)
      .find(row => old.position && same(dict(row.after).position, old.position) || Object.keys(dict(old.config)).length > 0 && same(dict(row.after).config, old.config));
    if (match) { pairs.set(match, removed); used.add(match); }
  }
  return pairs;
}

export function buildVersionTree(changes: VersionChange[], label: ActivityLabel = activity => readable(activity.type)): VersionNode[] {
  const group = (key: string, name: string): VersionNode => ({ key, label: name, actions: [], children: [] });
  const tasks = group("tasks", "Tasks"), connections = group("connections", "Connections"), schemas = group("schemas", "Schemas"),
    properties = group("properties", "Properties"), project = group("project", "Project");
  const typeOf = (value: unknown) => { const item = dict(value); return label({ type: String(item.type ?? ""), config: dict(item.config) }); };
  const taskNodes = new Map<string, VersionNode>();
  const byTask = new Map<string, VersionChange[]>();
  for (const change of changes) {
    if (!["Task", "Activity", "Flow"].includes(change.kind)) continue;
    let id = change.key.slice(change.key.indexOf(":") + 1);
    if (change.kind === "Activity") id = id.slice(0, -String(dict(change.after ?? change.before).id).length - 1);
    byTask.set(id, [...(byTask.get(id) || []), change]);
  }
  for (const [id, rows] of byTask) {
    const whole = rows.find(row => row.kind === "Task");
    const node: VersionNode = { key: `task:${id}`, label: whole?.name ?? rows[0].where, change: whole?.change ?? "changed", actions: [], children: [], source: whole };
    taskNodes.set(id, node); tasks.children.push(node);
    if (whole && whole.change !== "changed") {
      const list = dict(whole.after ?? whole.before).activities;
      node.children = (Array.isArray(list) ? list as Dict[] : []).map(item => ({
        key: `${node.key}:${item.id}`, label: String(item.name ?? item.id), detail: typeOf(item), change: whole.change, actions: [], children: [] }));
      continue;
    }
    if (whole) node.actions = taskActions(dict(whole.before), dict(whole.after));
    const activities = rows.filter(row => row.kind === "Activity"), pairs = pairRenames(activities), paired = new Set(pairs.values());
    const renamed = new Map<string, string>();
    for (const row of activities) {
      if (paired.has(row)) continue;
      const previous = pairs.get(row);
      const source = previous ? { ...row, change: "changed" as const, before: previous.before } : row;
      if (previous) renamed.set(previous.name, row.name);
      node.children.push({ key: row.key, label: row.name, detail: typeOf(row.after ?? row.before), change: previous ? "renamed" : row.change,
        actions: source.change === "changed" ? activityActions(dict(source.before), dict(source.after)) : [], children: [], source });
    }
    const flow = rows.find(row => row.kind === "Flow");
    const flowRows = flow ? flowActions(dict(flow.before), dict(flow.after), renamed) : [];
    if (flow && !flowRows.length && !renamed.size) flowRows.push("Transition details changed");
    if (flow && flowRows.length) node.children.push({ key: flow.key, label: "Transitions and loops", change: "changed", actions: flowRows, children: [], source: flow });
  }
  for (const change of changes) {
    const base = { key: change.key, label: change.name, change: change.change, children: [], source: change };
    const before = dict(change.before), after = dict(change.after), edited = change.change === "changed";
    if (change.kind === "Connection") connections.children.push({ ...base, detail: readable(String((change.after ? after : before).type ?? "")), actions: !edited ? [] : [
      ...changedKeys(before, after).filter(key => key !== "config" && key !== "id").map(key => key === "name" ? `Renamed from ${before.name}` : `${readable(key)} changed`),
      ...changedKeys(dict(before.config), dict(after.config)).map(key => settingAction(key, dict(before.config)[key], dict(after.config)[key]))] });
    else if (change.kind === "Schema") schemas.children.push({ ...base, actions: !edited ? [] :
      changedKeys(before, after).map(key => key === "name" ? `Renamed from ${before.name}` : `${readable(key)} changed`) });
    else if (change.kind === "Property") {
      const environment = change.where;
      let parent = properties.children.find(item => item.label === environment);
      if (!parent) properties.children.push(parent = group(`properties:${environment}`, environment));
      const secret = before.data_type === "password" || after.data_type === "password" || SECRET.test(change.name);
      parent.children.push({ ...base, actions: !edited ? [] : changedKeys(before, after).map(key => key === "value" && secret ? "Value changed" : settingAction(key, before[key], after[key])) });
    } else if (change.kind === "Project setting") {
      const name = change.key.slice("project:".length), list = PROJECT_LISTS[name];
      project.children.push({ ...base, label: list?.[0] ?? PROJECT_NAMES[name] ?? readable(name),
        actions: list ? memberActions(change.before, change.after, list[1]) : [settingAction(name, change.before, change.after)] });
    }
  }
  return [tasks, connections, schemas, properties, project].filter(node => node.children.length);
}

/** Number of changed objects in a tree: what its rows show, not how many settings differ. */
export const countChanges = (nodes: VersionNode[]): number =>
  nodes.reduce((total, node) => total + (!node.change ? countChanges(node.children)
    : node.change === "added" || node.change === "removed" ? 1 : (node.actions.length || !node.children.length ? 1 : 0) + countChanges(node.children)), 0);

/** One line for the version list, such as "Filters, Main · EMS-Connection". */
export function versionHeadline(nodes: VersionNode[], limit = 3) {
  if (!nodes.length) return "No changes";
  const names = nodes.flatMap(node => node.children.map(child => child.label));
  return names.slice(0, limit).join(", ") + (names.length > limit ? ` and ${names.length - limit} more` : "");
}
