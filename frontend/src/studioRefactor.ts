// Project-wide content search, "find usages" for task variables, and safe
// rename refactoring for environment properties and task variables.
//
// Everything here is pure: it reads a project snapshot and returns rows or a
// rewritten copy. References are parsed token by token (`${properties.key}`,
// `${connections.key}`, `${vars.name}`, getModuleProperty('key')) instead of
// replacing text, so a rename never touches similar names, constants or
// unrelated data. A rename refuses anything it cannot rewrite with certainty.
import type { SearchLocation } from "./projectSearch";
import type { TaskVariable } from "./TaskVariablesDialog";

type Config = Record<string, any>;
type RActivity = { id: string; name: string; type: string; config: Config; [key: string]: any };
type RGroup = { id?: string; name: string; type?: string; config: Config; [key: string]: any };
type REdge = { id: string; source: string; target?: string; label?: string; condition?: unknown; [key: string]: any };
type RVariable = { name: string; [key: string]: any };
export type RefactorTask = {
  id: string; name: string; kind?: string; package_path?: string; library_origin?: unknown;
  activities: RActivity[]; groups?: RGroup[]; transitions: REdge[]; task_variables?: RVariable[];
  [key: string]: any;
};
type RAsset = { id: string; name: string; package_path?: string; type?: string; config?: Config; content?: string; library_origin?: unknown; [key: string]: any };
type RProperty = { key: string; value: unknown; data_type?: string; [key: string]: any };
export type RefactorProject = {
  tasks: RefactorTask[]; resources: RAsset[]; schemas: RAsset[];
  properties: Record<string, RProperty[]>;
  custom_functions?: { name: string; expression?: string; [key: string]: any }[];
  [key: string]: any;
};

export type VariableTarget = { kind: "variable"; taskId: string; id: string };
export type RefactorLocation = SearchLocation | { kind: "taskVariables"; taskId: string; name?: string };
export type ContentRow = { key: string; name: string; kind: string; detail: string; snippet: string; location: RefactorLocation };
export type RefactorChange = { key: string; where: string; field: string; before: string; after: string; location: RefactorLocation };
export type RenamePlan<P> = { error: string; changes: RefactorChange[]; warnings: string[]; project: P | null };

const CONSTANT = "__mina_constant__:";
// Documents, samples and history stored on an activity. The runtime never
// resolves references in them, so they are neither searched nor rewritten.
const DATA_KEYS = new Set(["openApiDocument", "openApiReferenceDocuments", "templateHistory", "testCases",
  "contractBaseline", "sourceSchema", "targetSchema", "targetSchemaText", "sourceSchemaText", "schemaText",
  "interfaceSchemaText", "sampleData", "samplePayload"]);
// Program text: a `${...}` inside may be literal text or resolved by the
// engine. A rename never guesses; it asks the user to edit it first.
const PROGRAM_KEYS = new Set(["script", "xmlStylesheet", "xmlSource", "code", "pythonScript", "javascript"]);
// Free text for people. A mention there is reported, never a reason to refuse.
const NOTE_KEYS = new Set(["description", "notes", "documentation", "comment", "comments", "label", "title"]);
const SECRET_KEY = /pass(word)?|secret|token|private.?key|api.?key|credential/i;
const VARIABLE_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
const PROPERTY_KEY = /^[A-Za-z0-9_](?:[A-Za-z0-9_-]|\.(?=[A-Za-z0-9_]))*$/;
const TOKEN = /\$\{([^{}]+)\}/g;
const STOP = "Studio cannot prove these mentions are safe to rewrite. Update them by hand first, then rename:";

const visible = (item: { library_origin?: unknown }) => !item.library_origin;
const assetPath = (asset: { package_path?: string; name: string }) => `${asset.package_path || "Default"}/${asset.name}`;
const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const isProduction = (environment: string) => /^(prod|production)$/i.test(environment.trim());

/* ------------------------------------------------------------------ owners and locations */

type Owner = { name: string; kind: string; where: string; context: string; location: (path: string[]) => RefactorLocation };

// Turn a config path into the exact Input field when it lies inside a mapping.
function mappingField(config: Config, path: string[]): { path: string; occurrenceId?: string } | undefined {
  const [root, first, second] = path;
  if (root === "inputMappings" && first !== undefined) {
    if (first === "$occurrences") {
      const rule = config.inputMappings?.$occurrences?.[Number(second)];
      return typeof rule?.target === "string" ? { path: rule.target, occurrenceId: rule.occurrenceId } : undefined;
    }
    return { path: first, occurrenceId: undefined };
  }
  if (root === "mappings" && first !== undefined) {
    if (Array.isArray(config.mappings)) {
      const rule = config.mappings[Number(first)];
      return typeof rule?.target === "string" ? { path: rule.target, occurrenceId: rule.occurrenceId } : undefined;
    }
    return { path: first, occurrenceId: undefined };
  }
  return undefined;
}

type OwnedValue = { owner: Owner; value: unknown; root: string[] };

// Activities, then groups, then transitions, then tracked fields: the order the rename code relies on.
function taskOwners(task: RefactorTask): OwnedValue[] {
  const context = assetPath(task);
  const names = new Map((task.activities || []).map(item => [item.id, item.name]));
  return [
    ...(task.activities || []).map(activity => ({
      owner: { name: activity.name, kind: "Activity", where: `${context} / ${activity.name}`, context,
        location: (path: string[]): RefactorLocation => {
          const field = mappingField(activity.config || {}, path);
          return field ? { kind: "inputMapping", taskId: task.id, activityId: activity.id, field } : { kind: "task", id: task.id, activityId: activity.id };
        } },
      value: activity.config as unknown, root: [] as string[],
    })),
    ...(task.groups || []).map(group => ({
      owner: { name: group.name, kind: "Loop", where: `${context} / ${group.name}`, context,
        location: (): RefactorLocation => group.id ? { kind: "group", taskId: task.id, id: group.id } : { kind: "task", id: task.id } },
      value: group.config as unknown, root: [] as string[],
    })),
    ...(task.transitions || []).map(edge => {
      const label = `${names.get(edge.source) || edge.source}${edge.target ? ` → ${names.get(edge.target) || edge.target}` : ""}`;
      return {
        owner: { name: label, kind: "Transition", where: `${context} / ${label}`, context,
          location: (): RefactorLocation => ({ kind: "transition", taskId: task.id, id: edge.id }) },
        value: edge.condition, root: ["condition"],
      };
    }),
    ...(task.tracked_fields || []).map((field: Config) => ({
      owner: { name: String(field?.name || "Tracked field"), kind: "Tracked field", where: `${context} / Tracked fields / ${field?.name || ""}`, context,
        location: (): RefactorLocation => ({ kind: "task", id: task.id }) },
      value: field as unknown, root: [] as string[],
    })),
  ];
}

const fieldLabel = (path: string[]) => path.filter(part => part !== "$occurrences").join(".") || "value";

/* ------------------------------------------------------------------ walking */

type Leaf = { text: string; path: string[]; key: string };

// Every string the runtime may evaluate. Constants and data documents are skipped.
function leaves(value: unknown, path: string[] = [], out: Leaf[] = [], key = ""): Leaf[] {
  if (typeof value === "string") {
    if (!value.startsWith(CONSTANT)) out.push({ text: value, path, key });
  } else if (Array.isArray(value)) {
    value.forEach((item, index) => leaves(item, [...path, String(index)], out, key));
  } else if (value && typeof value === "object") {
    for (const [field, item] of Object.entries(value)) {
      if (field === "constant" || DATA_KEYS.has(field)) continue;
      leaves(item, [...path, field], out, field);
    }
  }
  return out;
}

// Rewrite evaluated strings, keeping object identity when nothing changed.
// Program text is never rewritten (see PROGRAM_KEYS).
function mapLeaves(value: unknown, rewrite: (text: string, path: string[], key: string) => string, path: string[] = [], key = ""): unknown {
  if (typeof value === "string") return value.startsWith(CONSTANT) ? value : rewrite(value, path, key);
  if (Array.isArray(value)) {
    let changed = false;
    const next = value.map((item, index) => {
      const result = mapLeaves(item, rewrite, [...path, String(index)], key);
      if (result !== item) changed = true;
      return result;
    });
    return changed ? next : value;
  }
  if (value && typeof value === "object") {
    let changed = false;
    const next: Config = {};
    for (const [field, item] of Object.entries(value)) {
      const skip = field === "constant" || DATA_KEYS.has(field) || PROGRAM_KEYS.has(field);
      const result = skip ? item : mapLeaves(item, rewrite, [...path, field], field);
      if (result !== item) changed = true;
      next[field] = result;
    }
    return changed ? next : value;
  }
  return value;
}

// Program fields whose text matches `test`.
function programFields(value: unknown, test: (text: string) => boolean, path: string[] = []): string[] {
  if (Array.isArray(value)) return value.flatMap((item, index) => programFields(item, test, [...path, String(index)]));
  if (!value || typeof value !== "object") return [];
  return Object.entries(value).flatMap(([field, item]) => PROGRAM_KEYS.has(field)
    ? (typeof item === "string" && test(item) ? [fieldLabel([...path, field])] : [])
    : field === "constant" || DATA_KEYS.has(field) ? [] : programFields(item, test, [...path, field]));
}

const outsideTokens = (text: string) => text.replace(TOKEN, " ");

/* ------------------------------------------------------------------ content search */

export type ContentSearchOptions = { matchCase?: boolean; limit?: number };

function snippet(text: string, index: number, length: number) {
  const start = Math.max(0, index - 40), end = Math.min(text.length, index + length + 40);
  return `${start ? "…" : ""}${text.slice(start, end).replace(/\s+/g, " ")}${end < text.length ? "…" : ""}`;
}

/** Search inside mappings, conditions, configuration values, task variable values,
 * property values and schemas. Secret-looking settings and password properties are skipped. */
export function searchProjectContent(project: RefactorProject, query: string, options: ContentSearchOptions = {}): { rows: ContentRow[]; total: number } {
  const needle = options.matchCase ? query : query.toLowerCase();
  const limit = options.limit ?? 200;
  const rows: ContentRow[] = [];
  let total = 0;
  if (query.trim().length < 2) return { rows, total };
  const find = (text: string) => (options.matchCase ? text : text.toLowerCase()).indexOf(needle);
  const add = (owner: Owner, path: string[], text: string, index: number) => {
    total++;
    if (rows.length < limit) rows.push({
      key: JSON.stringify([owner.where, owner.kind, path]), name: owner.name, kind: owner.kind,
      detail: `${owner.context} · ${fieldLabel(path)}`, snippet: snippet(text, index, needle.length), location: owner.location(path),
    });
  };
  const scan = (owner: Owner, value: unknown, root: string[] = []) => {
    for (const leaf of leaves(value, root)) {
      if (SECRET_KEY.test(leaf.key)) continue;
      const index = find(leaf.text);
      if (index >= 0) add(owner, leaf.path, leaf.text, index);
    }
  };
  for (const task of project.tasks.filter(visible)) {
    for (const { owner, value, root } of taskOwners(task)) scan(owner, value, root);
    for (const variable of task.task_variables || []) {
      const text = typeof variable.value === "string" ? variable.value : JSON.stringify(variable.value ?? null);
      const index = find(text);
      if (index >= 0) add({ name: variable.name, kind: "Task variable", where: `${assetPath(task)} / ${variable.name}`, context: assetPath(task),
        location: () => ({ kind: "taskVariables", taskId: task.id }) }, ["initial value"], text, index);
    }
  }
  for (const resource of (project.resources || []).filter(visible)) {
    scan({ name: resource.name, kind: "Connection", where: assetPath(resource), context: resource.package_path || "Default",
      location: () => ({ kind: "resource", id: resource.id }) }, resource.config);
  }
  for (const schema of (project.schemas || []).filter(visible)) {
    const content = String(schema.content || "");
    const index = find(content);
    if (index >= 0) add({ name: schema.name, kind: "Schema", where: assetPath(schema), context: schema.package_path || "Default",
      location: () => ({ kind: "schema", id: schema.id }) }, ["content"], content, index);
  }
  for (const [environment, properties] of Object.entries(project.properties || {})) {
    if (isProduction(environment)) continue;
    for (const property of properties) {
      if (property.data_type === "password" || SECRET_KEY.test(property.key)) continue;
      const text = typeof property.value === "string" ? property.value : JSON.stringify(property.value ?? null);
      const index = find(text);
      if (index >= 0) add({ name: property.key, kind: "Property value", where: `${environment}.properties / ${property.key}`, context: `${environment}.properties`,
        location: () => ({ kind: "property", key: property.key, environment }) }, ["value"], text, index);
    }
  }
  return { rows, total };
}

/* ------------------------------------------------------------------ task variables */

export function variableSearchRows(project: RefactorProject) {
  return project.tasks.filter(visible).flatMap(task => (task.task_variables || []).map(variable => ({
    key: JSON.stringify(["variable", task.id, variable.name]), name: variable.name, kind: "Variable",
    detail: `${assetPath(task)} · ${variable.data_type || "any"}`,
    location: { kind: "taskVariables" as const, taskId: task.id, name: variable.name },
    target: { kind: "variable" as const, taskId: task.id, id: variable.name },
  })));
}

const variableToken = (name: string, flags = "") => new RegExp(`\\$\\{vars\\.${escapeRegExp(name)}(?=[.\\[}])`, flags);

// Variables a group sets for its members. They shadow task variables of the same name.
function groupScopedNames(task: RefactorTask) {
  const names = new Set<string>();
  for (const group of task.groups || []) {
    const config = group.config || {};
    names.add(String(config.indexVariable || "index"));
    names.add(String(config.currentElementName || config.itemVariable || "currentElement"));
    names.add(String(config.accumulatorVariable || `${group.id}Results`));
    for (const local of Array.isArray(config.localVariables) ? config.localVariables : []) {
      if (typeof local === "string") names.add(local);
      else if (local && typeof local.name === "string") names.add(local.name);
    }
  }
  return names;
}

const isVariableActivity = (activity: RActivity) => activity.type === "basic" &&
  ["assign", "get_process_variable"].includes(activity.config?.operation);

// The literal variable name an Input mapping supplies, in any saved form.
function literalBinding(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  let text = value.trim();
  if (text.startsWith(CONSTANT) || text.startsWith('"')) {
    try {
      const decoded = JSON.parse(text.replace(CONSTANT, ""));
      if (typeof decoded !== "string") return undefined;
      text = decoded.trim();
    } catch { return undefined; }
  } else if (text.startsWith("'") && text.endsWith("'")) text = text.slice(1, -1).trim();
  return VARIABLE_NAME.test(text) ? text : undefined;
}

function rebind(value: string, name: string) {
  const text = value.trim();
  if (text.startsWith(CONSTANT)) return CONSTANT + JSON.stringify(name);
  if (text.startsWith('"')) return JSON.stringify(name);
  if (text.startsWith("'")) return `'${name}'`;
  return name;
}

function variableWrites(activity: RActivity, name: string): string[][] {
  const config = activity.config || {};
  const paths: string[][] = [];
  if (isVariableActivity(activity) && String(config.variable || "").trim() === name) paths.push(["variable"]);
  if (isVariableActivity(activity) && literalBinding(config.inputMappings?.variable) === name) paths.push(["inputMappings", "variable"]);
  if (config.outputName === name) paths.push(["outputName"]);
  if (config.errorPolicy?.outputVariable === name) paths.push(["errorPolicy", "outputVariable"]);
  return paths;
}

/** Every place in the task that reads or writes the variable. */
export function variableUsages(project: RefactorProject, target: VariableTarget): ContentRow[] {
  const task = project.tasks.find(item => item.id === target.taskId && visible(item));
  if (!task) return [];
  const token = variableToken(target.id);
  const rows: ContentRow[] = [];
  taskOwners(task).forEach(({ owner, value, root }, index) => {
    const paths = leaves(value, root).filter(leaf => token.test(leaf.text)).map(leaf => leaf.path);
    if (index < (task.activities || []).length) paths.push(...variableWrites(task.activities[index], target.id));
    if (paths.length) rows.push({
      key: JSON.stringify([owner.kind, owner.where]), name: owner.name, kind: owner.kind,
      detail: [owner.context, ...new Set(paths.map(fieldLabel))].join(" · "), snippet: "", location: owner.location(paths[0]),
    });
  });
  return rows;
}

/* ------------------------------------------------------------------ shared rename plumbing */

function changeRow(owner: Owner, path: string[], before: string, after: string): RefactorChange {
  return { key: JSON.stringify([owner.where, owner.kind, path, before]), where: owner.where, field: fieldLabel(path), before, after, location: owner.location(path) };
}

type Rewriter = { rewrite: (text: string) => string; references: (text: string) => boolean; bare: RegExp };

// Rewrite one owner's value; record changes and the mentions that stop a rename.
function rewriteOwned(owned: OwnedValue, rewriter: Rewriter, changes: RefactorChange[], blockers: string[], warnings: string[]) {
  const { owner, value, root } = owned;
  for (const field of programFields(value, text => rewriter.references(text) || rewriter.bare.test(text))) blockers.push(`${owner.where} · ${field}`);
  return mapLeaves(value, (text, path, key) => {
    const next = rewriter.rewrite(text);
    if (rewriter.bare.test(outsideTokens(next))) {
      const where = `${owner.where} · ${fieldLabel([...root, ...path])}`;
      if (NOTE_KEYS.has(key)) warnings.push(`${where} mentions the old name in text and was not changed.`);
      else blockers.push(where);
    }
    if (next !== text) changes.push(changeRow(owner, [...root, ...path], text, next));
    return next;
  }, root);
}

// Apply rewriteOwned to every activity, group and transition of a task.
function rewriteTask(task: RefactorTask, rewriter: Rewriter, changes: RefactorChange[], blockers: string[], warnings: string[],
  extra?: (activity: RActivity, config: Config, owner: Owner) => Config): RefactorTask {
  const owners = taskOwners(task);
  let changed = false;
  const activities = (task.activities || []).map((activity, index) => {
    let config = rewriteOwned(owners[index], rewriter, changes, blockers, warnings) as Config;
    if (extra) config = extra(activity, config, owners[index].owner);
    if (config === activity.config) return activity;
    changed = true;
    return { ...activity, config };
  });
  const groups = (task.groups || []).map((group, index) => {
    const config = rewriteOwned(owners[activities.length + index], rewriter, changes, blockers, warnings) as Config;
    if (config === group.config) return group;
    changed = true;
    return { ...group, config };
  });
  const transitions = (task.transitions || []).map((edge, index) => {
    const owned = owners[activities.length + (task.groups || []).length + index];
    const bwText = edge.bw_xpath ? JSON.stringify(edge.bw_xpath) : "";
    if (bwText && (rewriter.references(bwText) || rewriter.bare.test(bwText))) blockers.push(`${owned.owner.where} · imported XPath condition`);
    const condition = rewriteOwned(owned, rewriter, changes, blockers, warnings);
    if (condition === edge.condition) return edge;
    changed = true;
    return { ...edge, condition };
  });
  const first = activities.length + groups.length + transitions.length;
  const tracked = (task.tracked_fields || []).map((field: Config, index: number) => {
    const next = rewriteOwned(owners[first + index], rewriter, changes, blockers, warnings) as Config;
    if (next !== field) changed = true;
    return next;
  });
  return changed ? { ...task, activities, ...(task.transitions ? { transitions } : {}), ...(task.groups ? { groups } : {}),
    ...(task.tracked_fields ? { tracked_fields: tracked } : {}) } : task;
}

// `process` is a legacy copy of one task; Studio rebuilds it, as after any task edit.
const stale = (project: RefactorProject) => project.process != null ? { process: undefined } : {};

const refused = <P>(blockers: string[], changes: RefactorChange[]): RenamePlan<P> =>
  ({ error: `${STOP} ${[...new Set(blockers)].join("; ")}`, changes, warnings: [], project: null });

/* ------------------------------------------------------------------ property rename */

export function propertyKeys(project: RefactorProject) {
  return [...new Set(Object.values(project.properties || {}).flatMap(items => items.map(item => item.key)))].sort();
}

/** Which property key a `${...}` body refers to, and the path after it. */
export function propertyReference(body: string, keys: Set<string>): { key: string; suffix: string; prefix: string } | undefined {
  if (body.startsWith("properties.")) {
    const rest = body.slice("properties.".length);
    if (keys.has(rest)) return { key: rest, suffix: "", prefix: "properties." };
    // A JSON property read with a path (${properties.limits.max}) belongs to the
    // longest declared key it starts with.
    let best = "";
    for (const key of keys) if (key.length > best.length && (rest.startsWith(key + ".") || rest.startsWith(key + "["))) best = key;
    return best ? { key: best, suffix: rest.slice(best.length), prefix: "properties." } : { key: rest, suffix: "", prefix: "properties." };
  }
  // ${connections.amqp.host} reads the property named connections.amqp.host.
  if (body.startsWith("connections.") && keys.has(body)) return { key: body, suffix: "", prefix: "" };
  return undefined;
}

export function rewritePropertyText(text: string, from: string, to: string, keys: Set<string>) {
  return text.replace(TOKEN, (token, body: string) => {
    const reference = propertyReference(body, keys);
    return reference && reference.key === from ? `\${${reference.prefix}${to}${reference.suffix}}` : token;
  }).replace(new RegExp(`(getModuleProperty\\(\\s*)(['"])${escapeRegExp(from)}\\2(\\s*\\))`, "g"),
    (_match, open: string, quote: string, close: string) => `${open}${quote}${to}${quote}${close}`);
}

export function validatePropertyRename(project: RefactorProject, from: string, to: string): string {
  const keys = propertyKeys(project);
  if (!keys.includes(from)) return `Property "${from}" does not exist.`;
  if (!to) return "Enter a new property name.";
  if (to === from) return "Enter a different name.";
  if (!PROPERTY_KEY.test(to)) return "Use letters, digits, _ and -, with single dots between parts (for example orders.topic).";
  if (keys.includes(to)) return `A property named "${to}" already exists.`;
  const overlap = keys.find(key => key !== from && (key.startsWith(to + ".") || to.startsWith(key + ".")));
  if (overlap) return `"${to}" would overlap with the property "${overlap}". Choose a name that is not a parent or child of another property.`;
  if (from.startsWith("connections.") && !to.startsWith("connections.") &&
      JSON.stringify([project.tasks, project.resources, project.schemas]).includes(`\${${from}}`)) {
    return `"${from}" is used as \${${from}}. Keep the "connections." prefix so those references still resolve.`;
  }
  return "";
}

/** Plan a rename of an environment property in every environment and every reference. */
export function planPropertyRename<P extends RefactorProject>(project: P, from: string, rawTo: string): RenamePlan<P> {
  const to = rawTo.trim();
  const error = validatePropertyRename(project, from, to);
  if (error) return { error, changes: [], warnings: [], project: null };
  const keys = new Set(propertyKeys(project));
  const changes: RefactorChange[] = [], warnings: string[] = [], blockers: string[] = [];
  const rewrite = (text: string) => rewritePropertyText(text, from, to, keys);
  const rewriter: Rewriter = {
    rewrite, references: text => rewrite(text) !== text,
    // properties.key or $properties/key written outside ${...}, as in an XPath or script.
    bare: new RegExp(`(?:^|[^\\w.-])\\$?properties[./]${escapeRegExp(from)}(?![\\w-]|\\.[\\w])`),
  };
  for (const task of project.tasks.filter(item => !visible(item))) {
    if (rewriter.references(JSON.stringify(task))) blockers.push(`${assetPath(task)} (installed library task, read-only)`);
  }
  const tasks = project.tasks.map(task => visible(task) ? rewriteTask(task, rewriter, changes, blockers, warnings) : task);
  const resources = (project.resources || []).map(resource => {
    if (!visible(resource)) return resource;
    const owner: Owner = { name: resource.name, kind: "Connection", where: assetPath(resource), context: resource.package_path || "Default",
      location: () => ({ kind: "resource", id: resource.id }) };
    const config = rewriteOwned({ owner, value: resource.config, root: [] }, rewriter, changes, blockers, warnings) as Config;
    return config === resource.config ? resource : { ...resource, config };
  });
  const schemas = (project.schemas || []).map(schema => {
    const content = schema.content;
    if (!visible(schema) || typeof content !== "string" || !content.trimStart().startsWith("{") || !content.includes('"dataFormat"')) return schema;
    const next = rewrite(content);
    if (next === content) return schema;
    const excerpt = (text: string, key: string) => (text.match(new RegExp(`.{0,30}properties\\.${escapeRegExp(key)}.{0,30}`)) || [""])[0];
    changes.push(changeRow({ name: schema.name, kind: "Data Format", where: assetPath(schema), context: schema.package_path || "Default",
      location: () => ({ kind: "schema", id: schema.id }) }, ["content"], excerpt(content, from), excerpt(next, to)));
    return { ...schema, content: next };
  });
  const properties: Record<string, RProperty[]> = {};
  for (const [environment, items] of Object.entries(project.properties || {})) {
    properties[environment] = items.map(item => {
      const owner: Owner = { name: item.key, kind: "Property", where: `${environment}.properties`, context: `${environment}.properties`,
        location: () => ({ kind: "property", key: item.key === from ? to : item.key, environment }) };
      let next = item;
      if (typeof item.value === "string" && item.data_type !== "password") {
        const value = rewrite(item.value);
        if (value !== item.value) { changes.push(changeRow(owner, [item.key], item.value, value)); next = { ...next, value }; }
      }
      if (item.key === from) {
        changes.push(changeRow(owner, ["key"], from, to));
        next = { ...next, key: to };
      }
      return next;
    });
  }
  const customFunctions = project.custom_functions?.map(item => {
    if (typeof item.expression !== "string") return item;
    const expression = rewrite(item.expression);
    if (expression === item.expression) return item;
    changes.push(changeRow({ name: item.name, kind: "Custom function", where: `Custom function ${item.name}`, context: "Custom functions",
      location: () => ({ kind: "library" }) }, ["expression"], item.expression, expression));
    return { ...item, expression };
  });
  if (blockers.length) return refused(blockers, changes);
  const handled = new Set(["tasks", "resources", "schemas", "properties", "custom_functions", "process"]);
  for (const [area, value] of Object.entries(project)) {
    if (handled.has(area) || value == null || typeof value !== "object") continue;
    const text = JSON.stringify(value);
    if (text.includes(`properties.${from}`) || text.includes(JSON.stringify(from))) warnings.push(`${area} mentions "${from}" and was not changed. Review it after the rename.`);
  }
  return { error: "", changes, warnings, project: { ...project, tasks, ...(project.resources ? { resources } : {}), ...(project.schemas ? { schemas } : {}), properties, ...(customFunctions ? { custom_functions: customFunctions } : {}), ...stale(project) } };
}

export type PropertyEditorPlan<P> = { error: string; project: P | null; renamed: [string, string][]; changes: number; warnings: string[] };

/** Save the Property Editor table of one environment. A row whose key was
 * edited is a rename: it goes through planPropertyRename, so every reference
 * and every other environment follows, exactly like Project Search → Rename.
 * `originals[i]` is the key row i had when the editor opened (undefined for a
 * new row). A renamed key that is still present in the table (the user added
 * a new row with the old name) is not a rename. */
export function planPropertyEditorSave<P extends RefactorProject>(project: P, environment: string, items: RProperty[], originals: (string | undefined)[]): PropertyEditorPlan<P> {
  const before = new Set((project.properties?.[environment] || []).map(item => item.key));
  // Keys taken by new rows; a key taken by another renamed row is a chain (a → b, b → c).
  const finalKeys = new Set(items.filter((_item, index) => !originals[index]).map(item => item.key));
  const seen = new Set<string>();
  const renames: [string, string][] = [];
  items.forEach((item, index) => {
    const from = originals[index];
    if (!from || from === item.key || !before.has(from) || finalKeys.has(from) || seen.has(from)) return;
    seen.add(from);
    renames.push([from, item.key]);
  });
  // A rename to a name another rename frees (a → b, b → c) must run after it.
  // A cycle (a ↔ b) is left in order and refused as "already exists".
  const ordered: [string, string][] = [];
  const pending = [...renames];
  while (pending.length) {
    const index = pending.findIndex(([, to]) => !pending.some(([from]) => from === to));
    ordered.push(...pending.splice(Math.max(index, 0), 1));
  }
  // Rows deleted in the table no longer block a rename to their name.
  const kept = new Set(originals.filter(Boolean));
  let next: P = { ...project, properties: { ...project.properties, [environment]: (project.properties?.[environment] || []).filter(item => kept.has(item.key)) } };
  let changes = 0;
  const warnings: string[] = [];
  let values = items;
  for (const [from, to] of ordered) {
    const keys = new Set(propertyKeys(next));
    const plan = planPropertyRename(next, from, to);
    if (!plan.project) return { error: `Cannot rename "${from}" to "${to}". ${plan.error}`, project: null, renamed: [], changes: 0, warnings: [] };
    next = plan.project;
    changes += plan.changes.length;
    warnings.push(...plan.warnings);
    values = values.map(item => typeof item.value === "string" && item.data_type !== "password"
      ? { ...item, value: rewritePropertyText(item.value, from, to, keys) } : item);
  }
  return { error: "", project: { ...next, properties: { ...next.properties, [environment]: values } }, renamed: ordered, changes, warnings };
}

/* ------------------------------------------------------------------ variable rename */

export function validateVariableRename(project: RefactorProject, target: VariableTarget, to: string): string {
  const task = project.tasks.find(item => item.id === target.taskId);
  if (!task || !visible(task)) return "This task cannot be changed.";
  if (!(task.task_variables || []).some(variable => variable.name === target.id)) return `Task variable "${target.id}" does not exist.`;
  if (!to) return "Enter a new variable name.";
  if (to === target.id) return "Enter a different name.";
  if (!VARIABLE_NAME.test(to)) return "Use a letter or _ first, then letters, digits or _.";
  if ((task.task_variables || []).some(variable => variable.name === to)) return `A task variable named "${to}" already exists.`;
  const scoped = groupScopedNames(task);
  for (const name of [target.id, to]) if (scoped.has(name)) {
    return `A loop in this task sets its own "${name}" variable for its members. Change the loop variable first so the two cannot be confused.`;
  }
  const token = variableToken(to);
  if (taskOwners(task).some(({ value, root }) => leaves(value, root).some(leaf => token.test(leaf.text))) ||
      (task.activities || []).some(activity => variableWrites(activity, to).length)) {
    return `"${to}" is already used in this task. Choose an unused name.`;
  }
  return "";
}

/** Plan a rename of a task variable: its declaration, every ${vars.name} reference and every activity that reads or writes it. */
export function planVariableRename<P extends RefactorProject>(project: P, target: VariableTarget, rawTo: string): RenamePlan<P> {
  const to = rawTo.trim();
  const error = validateVariableRename(project, target, to);
  if (error) return { error, changes: [], warnings: [], project: null };
  const from = target.id;
  const token = variableToken(from);
  const rewriter: Rewriter = {
    rewrite: text => text.replace(variableToken(from, "g"), `\${vars.${to}`),
    references: text => token.test(text),
    // vars.name, vars/name, vars['name'] or $name written outside ${...}.
    bare: new RegExp(`(?:vars\\s*[./]\\s*|vars\\[\\s*['"]|\\$)${escapeRegExp(from)}(?![\\w-])`),
  };
  const changes: RefactorChange[] = [], warnings: string[] = [], blockers: string[] = [];
  const task = project.tasks.find(item => item.id === target.taskId)!;
  const renamed = rewriteTask(task, rewriter, changes, blockers, warnings, (activity, config, owner) => {
    let next = config;
    const bound = next.inputMappings?.variable;
    if (isVariableActivity(activity)) {
      if (String(next.variable || "").trim() === from) {
        changes.push(changeRow(owner, ["variable"], String(next.variable), to));
        next = { ...next, variable: to };
      }
      // A name calculated at run time could be this variable: never guess.
      if (bound != null && literalBinding(bound) === undefined && !(typeof bound === "string" && !bound.trim())) {
        blockers.push(`${owner.where} · the variable name is calculated at run time`);
      } else if (literalBinding(bound) === from) {
        const value = rebind(bound, to);
        changes.push(changeRow(owner, ["inputMappings", "variable"], bound, value));
        next = { ...next, inputMappings: { ...next.inputMappings, variable: value } };
      }
    }
    if (next.outputName === from) {
      changes.push(changeRow(owner, ["outputName"], from, to));
      next = { ...next, outputName: to };
    }
    if (next.errorPolicy?.outputVariable === from) {
      changes.push(changeRow(owner, ["errorPolicy", "outputVariable"], from, to));
      next = { ...next, errorPolicy: { ...next.errorPolicy, outputVariable: to } };
    }
    return next;
  });
  if (blockers.length) return refused(blockers, changes);
  changes.unshift(changeRow({ name: from, kind: "Task variable", where: `${assetPath(task)} / Task Variables`, context: assetPath(task),
    location: () => ({ kind: "taskVariables", taskId: task.id }) }, ["name"], from, to));
  for (const [area, value] of Object.entries(project)) {
    if (area === "tasks" || area === "process" || value == null || typeof value !== "object") continue;
    if (JSON.stringify(value).includes(`vars.${from}`)) warnings.push(`${area} mentions vars.${from} and was not changed. Review it after the rename.`);
  }
  const result: RefactorTask = {
    ...renamed, task_variables: (task.task_variables || []).map(variable => variable.name === from ? { ...variable, name: to } : variable),
  };
  return { error: "", changes, warnings, project: { ...project, tasks: project.tasks.map(item => item.id === task.id ? result : item), ...stale(project) } };
}

/** Save the variables of one task. A variable that is in use and was given a new
 * name goes through planVariableRename, so its references follow. `originals[i]`
 * is the name variable i had when the editor opened, undefined for a new one. */
export function planTaskVariablesSave<P extends RefactorProject>(project: P, taskId: string, variables: TaskVariable[],
  originals: (string | undefined)[]): { error: string; project: P | null; renamed: [string, string][]; changes: number } {
  const refuse = (error: string) => ({ error, project: null, renamed: [], changes: 0 });
  const kept = new Set(originals.filter(Boolean));
  const withVariables = (current: P, change: (items: RVariable[]) => RVariable[]): P => ({ ...current, ...stale(current),
    tasks: current.tasks.map(task => task.id === taskId && visible(task) ? { ...task, task_variables: change(task.task_variables || []) } : task) });
  // A deleted variable no longer blocks a rename to its name.
  let next = withVariables(project, items => items.filter(item => kept.has(item.name)));
  const pending = variables.flatMap((variable, index): [string, string][] => {
    const from = originals[index];
    return from && from !== variable.name && variableUsages(project, { kind: "variable", taskId, id: from }).length ? [[from, variable.name]] : [];
  });
  // Unused variables simply take their new name; that also frees the old one.
  const used = new Set(pending.map(([from]) => from));
  const plain = new Map(variables.flatMap((variable, index): [string, string][] => {
    const from = originals[index];
    return from && from !== variable.name && !used.has(from) ? [[from, variable.name]] : [];
  }));
  next = withVariables(next, items => items.map(item => plain.has(item.name) ? { ...item, name: plain.get(item.name)! } : item));
  const renamed: [string, string][] = [];
  let changes = 0;
  while (pending.length) {
    // a → b runs after b → c. A swap (a ↔ b) is refused as "already exists".
    const index = pending.findIndex(([, to]) => !pending.some(([from]) => from === to));
    const [from, to] = pending.splice(Math.max(index, 0), 1)[0];
    const plan = planVariableRename(next, { kind: "variable", taskId, id: from }, to);
    if (!plan.project) return refuse(`Cannot rename "${from}" to "${to}". ${plan.error}`);
    next = plan.project;
    changes += plan.changes.length - 1;
    renamed.push([from, to]);
  }
  return { error: "", project: withVariables(next, () => variables), renamed, changes };
}
