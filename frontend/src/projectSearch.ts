import { lookupUsages, type LookupProject } from "./lookupReferences";
import { sharedVariableKey, sharedVariableUsages } from "./sharedVariableResources";
import type { SharedVariable } from "./TaskVariablesDialog";
import { activityReferenceName, reservedReferenceNames, resolveWorkspaceSubtask, type NamedPackageObject } from "./studioObjectName";
import { fillProperties, propertyCalls, propertyReference } from "./propertyNames";
import { activityMappingRules, dataComposeRuleList } from "./mapperLoopMappings";
import type { InputTarget } from "./inputTargetNavigation";
import type { StudioLocation, NavigationPackage } from "./studioNavigation";

export type AssetReferenceTarget = { kind: "task" | "resource" | "schema" | "property"; id: string };
type ActivityReferenceTarget = { kind: "activity"; taskId: string; id: string };
/** `id` is the table name, or the shared variable's resource ID. */
type SharedDataTarget = { kind: "lookup" | "sharedVariable"; id: string };
export type ReferenceTarget = AssetReferenceTarget | ActivityReferenceTarget | SharedDataTarget;
export type SearchLocation = StudioLocation | { kind: "property"; key: string; environment: string } | { kind: "library"; alias?: string }
  | { kind: "lookup"; name: string } | { kind: "sharedVariables"; id: string }
  | { kind: "inputMapping"; taskId: string; activityId: string; field?: InputTarget }
  | { kind: "transition"; taskId: string; id: string }
  | { kind: "group"; taskId: string; id: string }
  | { kind: "file"; path: string };
/** The task that holds a place, or undefined when it is not in a task. */
export const locationTask = (location: { kind: string; id?: string; taskId?: string }) => location.kind === "task" ? location.id : location.taskId;
type SearchAsset = NamedPackageObject & { type?: string; config?: object; content?: string; source_path?: string; library_origin?: {alias: string; public: boolean} | null };
type Activity = { id: string; name: string; type: string; config: Record<string, unknown> };
type SearchTask = SearchAsset & { kind: string; activities: Activity[]; task_variables?: {name: string; schema_id?: string}[]; groups?: {id?: string; name: string; config: object}[]; notes?: {id: string; text: string}[];
  transitions?: {id: string; source: string; target?: string; condition?: unknown}[] };
export type SearchProject = {
  tasks: SearchTask[];
  resources: SearchAsset[];
  schemas: SearchAsset[];
  properties: Record<string, {key: string; value: unknown}[]>;
  active_environment: string;
  lookup_tables?: Record<string, Record<string, object>>;
  shared_variables?: SharedVariable[];
  custom_functions?: { name: string; expression?: string }[];
  libraries?: { alias: string; library: { name: string; version: string } }[];
  files?: { folder: string; name: string }[];
};
export type ProjectSearchRow = {
  key: string;
  name: string;
  kind: string;
  detail: string;
  location: SearchLocation;
  target?: ReferenceTarget;
};

const assetKinds = { tasks: "task", resources: "resource", schemas: "schema" } as const;
export const projectSearchKinds = ["Task", "Activity", "Folder", "Connection", "Schema", "Property", "Lookup Table", "Shared Variable", "Library", "File", "Note"];
const visible = (item: SearchAsset) => !item.library_origin || item.library_origin.public;
const assetLabel = (kind: AssetReferenceTarget["kind"]) => kind === "resource" ? "Connection" : kind === "schema" ? "Schema" : "Task";
const assetPath = (asset: SearchAsset) => `${asset.package_path || "Default"}/${asset.name}`;

export function projectSearchIndex(project: SearchProject, packages: Partial<Record<NavigationPackage,string[]>>): ProjectSearchRow[] {
  const results: ProjectSearchRow[] = [];
  for (const category of ["tasks", "resources", "schemas"] as const) {
    const kind = assetKinds[category];
    for (const item of project[category].filter(visible)) {
      results.push({
        key: JSON.stringify([kind, item.id]), name: item.name, kind: assetLabel(kind),
        detail: [item.package_path || "Default", item.type, item.library_origin?.alias].filter(Boolean).join(" · "),
        location: item.library_origin ? {kind: "library", alias: item.library_origin.alias} : {kind, id: item.id}, target: {kind, id: item.id},
      });
    }
    for (const path of packages[category] || []) results.push({
      key: JSON.stringify(["folder", category, path]), name: path, kind: "Folder",
      detail: category === "tasks" ? "Tasks" : category === "resources" ? "Connections" : "Schemas",
      location: {kind: "package", category, path},
    });
  }
  for (const task of project.tasks.filter(item => !item.library_origin)) {
    for (const activity of task.activities) results.push({
      key: JSON.stringify(["activity", task.id, activity.id]), name: activity.name,
      kind: "Activity", detail: [assetPath(task), activity.type, activity.config.operation].filter(Boolean).join(" · "),
      location: {kind: "task", id: task.id, activityId: activity.id},
      target: {kind: "activity", taskId: task.id, id: activity.id},
    });
    for (const note of task.notes || []) if (note.text.trim()) results.push({
      key: JSON.stringify(["note", task.id, note.id]), name: note.text.trim().replace(/\s+/g, " ").slice(0, 200), kind: "Note",
      detail: assetPath(task), location: {kind: "task", id: task.id},
    });
  }
  for (const [environment, properties] of Object.entries(project.properties)) {
    for (const property of properties) results.push({
      key: JSON.stringify(["property", environment, property.key]), name: property.key, kind: "Property",
      detail: `${environment}.properties`, location: {kind: "property", environment, key: property.key},
      target: {kind: "property", id: property.key},
    });
  }
  for (const [name, layers] of Object.entries(project.lookup_tables || {})) results.push({
    key: JSON.stringify(["lookup", name]), name, kind: "Lookup Table",
    detail: Object.entries(layers).map(([layer, entries]) => `${layer === "*" ? "All environments" : layer}: ${Object.keys(entries).length}`).join(" · "),
    location: {kind: "lookup", name}, target: {kind: "lookup", id: name},
  });
  for (const variable of project.shared_variables || []) {
    const id = sharedVariableKey(variable);
    results.push({key: JSON.stringify(["shared", id]), name: variable.name, kind: "Shared Variable",
      detail: `${variable.scope === "job" ? "Job" : "Application"} · ${variable.data_type || "any"}`,
      location: {kind: "sharedVariables", id}, target: {kind: "sharedVariable", id}});
  }
  for (const pin of project.libraries || []) results.push({
    key: JSON.stringify(["library", pin.alias]), name: pin.library.name, kind: "Library",
    detail: `${pin.alias} · ${pin.library.version}`, location: {kind: "library", alias: pin.alias},
  });
  for (const file of project.files || []) results.push({
    key: JSON.stringify(["file", file.folder, file.name]), name: file.name, kind: "File", detail: file.folder, location: {kind: "file", path: `${file.folder}/${file.name}`},
  });
  return results;
}

export function searchProject(rows: ProjectSearchRow[], query: string, kind: string): ProjectSearchRow[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return rows.filter(row => {
    if (kind && row.kind !== kind) return false;
    const text = `${row.name} ${row.detail} ${row.kind}`.toLowerCase();
    return tokens.every(token => text.includes(token));
  });
}

function activityReferences(project: SearchProject, target: ActivityReferenceTarget): ProjectSearchRow[] {
  const task = project.tasks.find(item => item.id === target.taskId && !item.library_origin);
  const activity = task?.activities.find(item => item.id === target.id);
  if (!task || !activity) return [];
  const ids = new Set([activity.id, activityReferenceName(activity.name)]);
  const matches = (expression: string, condition: boolean) => {
    const references = condition
      ? /"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'|\$\{([^{}]+)\}/g
      : /\$\{([^{}]+)\}/g;
    return [...expression.matchAll(references)].some(([, reference]) => {
      // activities["Name"] and activities.Name are the same reference.
      const segments = reference?.trim().split(/[.\[]/).map(part => part.trim().replace(/^['"]|['"]?\s*\]$/g, "")) ?? [];
      return segments[0] === "activities" ? ids.has(segments[1])
        : segments[0] === "tasks" ? segments[1] === task.id && segments[2] === "activities" && ids.has(segments[3])
        : !reservedReferenceNames.has(segments[0]) && ids.has(segments[0]);
    });
  };
  const paths = (value: unknown, path: string, condition = false): string[] => {
    // A mapped constant is text, even when it looks like a reference.
    if (typeof value === "string") return !value.startsWith("__mina_constant__:") && matches(value, condition) ? [path] : [];
    if (Array.isArray(value)) return value.flatMap((entry, index) => paths(entry, `${path}[${index + 1}]`, condition));
    if (!value || typeof value !== "object") return [];
    return Object.entries(value).flatMap(([key, entry]) => key === "constant" ? [] :
      paths(entry, path ? `${path}.${key}` : key, condition || key === "condition"));
  };
  const rows: ProjectSearchRow[] = [];
  const activityNames = new Map(task.activities.map(item => [item.id, item.name]));
  const add = (name: string, kind: string, location: SearchLocation, fields: string[]) => {
    if (fields.length) rows.push({key: JSON.stringify([location, name, fields[0]]), name, kind, location,
      detail: [assetPath(task), ...fields].join(" · ")});
  };
  for (const consumer of task.activities) {
    const {inputMappings, mappings, ...config} = consumer.config;
    const inputRules = inputMappings && !Array.isArray(inputMappings) && typeof inputMappings === "object"
      ? activityMappingRules(inputMappings) : [];
    for (const rule of [...inputRules, ...dataComposeRuleList(mappings)]) {
      if (rule?.enabled === false || typeof rule?.target !== "string") continue;
      const {target: path, occurrenceId, inputValue, ...expression} = rule;
      const location: SearchLocation = {kind: "inputMapping", taskId: task.id, activityId: consumer.id, field: {path, occurrenceId}};
      add(consumer.name, "Input mapping", location, paths(inputValue ?? expression, path));
    }
    add(consumer.name, "Activity configuration", {kind: "task", id: task.id, activityId: consumer.id}, paths(config, ""));
  }
  for (const group of task.groups || []) add(group.name, "Loop", group.id ? {kind: "group", taskId: task.id, id: group.id} :
    {kind: "task", id: task.id}, paths(group.config, ""));
  for (const edge of task.transitions || []) {
    const source = activityNames.get(edge.source) || edge.source;
    const destination = edge.target && (activityNames.get(edge.target) || edge.target);
    add(destination ? `${source} → ${destination}` : source, "Transition condition",
      {kind: "transition", taskId: task.id, id: edge.id}, paths(edge.condition, "condition", true));
  }
  return rows;
}

/** Every text in the settings with its place. Kept per settings object while many targets are looked up in one project. */
export type SettingTexts = WeakMap<object, (readonly [path: string, text: string])[]>;
function settingTexts(config: unknown, path: string): (readonly [string, string])[] {
  if (typeof config === "string") return config ? [[path, config]] : [];
  if (Array.isArray(config)) return config.flatMap(child => settingTexts(child, path));
  return config && typeof config === "object" ? Object.entries(config).flatMap(([field, child]) => settingTexts(child, path ? `${path}.${field}` : field)) : [];
}

export function projectReferences(project: SearchProject, target: ReferenceTarget, texts: SettingTexts = new WeakMap()): ProjectSearchRow[] {
  if (target.kind === "activity") return activityReferences(project, target);
  if (target.kind === "lookup") return lookupUsages(project as unknown as LookupProject, target.id);
  if (target.kind === "sharedVariable") return sharedVariableUsages(project.tasks, project.shared_variables || [], target.id);
  const profiles = Object.entries(project.properties).map(([environment, entries]) =>
    [environment, new Map(entries.map(item => [item.key, item.value]))] as const);
  const results: ProjectSearchRow[] = [];
  const assets = target.kind === "resource" ? project.resources : target.kind === "schema" ? project.schemas : [];
  const asset = assets.find(item => item.id === target.id);
  const propertyKeys = new Set(Object.values(project.properties).flatMap(entries => entries.map(item => item.key)));
  const usesProperty = (text: string) => [...text.matchAll(/\$\{([^{}]+)\}/g)].some(match => propertyReference(match[1], propertyKeys)?.key === target.id) ||
    propertyCalls(text).includes(target.id);

  const matchesSelector = (value: string) => {
    if (target.kind === "task") return resolveWorkspaceSubtask(project.tasks, value.trim())?.id === target.id;
    if (value === target.id) return true;
    return target.kind === "schema" && asset?.name === value &&
      !assets.some(item => item.id === value && item.id !== target.id) &&
      assets.filter(item => item.name === value).length === 1;
  };
  const selector = target.kind === "task" ? /^(?:dynamic)?taskid$/ :
    target.kind === "resource" ? /(?:resourceid|connectionid|managerid)$/ :
    /(?:schemaid|formatassetid|dataformatid)$/;
  const scan = (config: string, path: string, matches: Set<string>) => {
    if (target.kind === "property") {
      // A use always spells the whole name; most texts do not, and reading each reference is slow.
      if (config.includes(target.id) && usesProperty(config)) matches.add(path);
      return;
    }
    const field = path.slice(path.lastIndexOf(".") + 1).toLowerCase();
    if (target.kind === "task" && field === "mcptools") {
      if (config.split("\n").some(line => matchesSelector(line.split("|")[0]))) matches.add(path);
      return;
    }
    if (!selector.test(field)) return;
    if (matchesSelector(config)) matches.add(path);
    if (/^\$\{[^{}]+\}$/.test(config)) {
      const environments = profiles.filter(([, values]) => {
        const value = fillProperties(config, values);
        return typeof value === "string" && matchesSelector(value);
      }).map(([environment]) => environment);
      if (environments.length) matches.add(`${path} (${environments.join(", ")})`);
    }
  };

  const add = (row: Omit<ProjectSearchRow, "detail">, config: unknown, path: string, context: string) => {
    const matches = new Set<string>();
    const cache = config && typeof config === "object" && !path ? config : undefined;
    let entries = cache && texts.get(cache);
    if (!entries) {
      entries = settingTexts(config, path);
      if (cache) texts.set(cache, entries);
    }
    for (const [place, text] of entries) scan(text, place, matches);
    if (matches.size) results.push({...row, detail: [context, ...matches].filter(Boolean).join(" · ")});
  };
  for (const task of project.tasks.filter(item => !item.library_origin)) {
    for (const activity of task.activities) add({
      key: JSON.stringify([task.id, activity.id]), name: activity.name, kind: "Activity",
      location: {kind: "task", id: task.id, activityId: activity.id},
    }, activity.config, "", assetPath(task));
    for (const [index, group] of (task.groups || []).entries()) add({
      key: JSON.stringify([task.id, "group", index]), name: group.name, kind: "Loop",
      location: group.id ? {kind: "group", taskId: task.id, id: group.id} : {kind: "task", id: task.id},
    }, group.config, "", assetPath(task));
    for (const edge of task.transitions || []) add({
      key: JSON.stringify([task.id, "transition", edge.id]), name: "Transition condition", kind: "Transition",
      location: {kind: "transition", taskId: task.id, id: edge.id},
    }, edge.condition, "condition", assetPath(task));
  }
  for (const resource of project.resources.filter(item => !item.library_origin)) add({
    key: JSON.stringify(["connection", resource.id]), name: resource.name, kind: "Connection",
    location: {kind:"resource", id:resource.id},
  }, resource.config, "", resource.package_path || "Default");
  if (target.kind === "property") {
    // Another property's value and a custom function can read it too.
    for (const [environment, entries] of Object.entries(project.properties)) for (const item of entries) if (item.key !== target.id) add({
      key: JSON.stringify(["property", environment, item.key]), name: item.key, kind: "Property",
      location: {kind: "property", environment, key: item.key},
    }, item.value, "value", `${environment}.properties`);
    for (const item of project.custom_functions || []) add({
      key: JSON.stringify(["function", item.name]), name: item.name, kind: "Custom function", location: {kind: "library"},
    }, item.expression, "expression", "Custom functions");
  }
  if (target.kind === "schema") {
    // Variable declarations name their schema directly.
    for (const task of project.tasks.filter(item => !item.library_origin)) for (const variable of task.task_variables || []) {
      if (variable.schema_id === target.id) results.push({key: JSON.stringify([task.id, "variable", variable.name]), name: variable.name,
        kind: "Task Variable", detail: assetPath(task), location: {kind: "task", id: task.id}});
    }
    for (const variable of project.shared_variables || []) if (variable.schema_id === target.id) results.push({
      key: JSON.stringify(["shared", sharedVariableKey(variable)]), name: variable.name, kind: "Shared Variable",
      detail: "Shared Variables", location: {kind: "sharedVariables", id: sharedVariableKey(variable)}});
  }
  if (target.kind === "schema" && asset) {
    // An imported or included document is named by its file, as in schemaLocation="types/Order.xsd".
    const file = (path: string) => path.split(/[\\/]/).pop()!.toLowerCase();
    const files = new Set([file(asset.name), file(asset.source_path || asset.name)]);
    for (const schema of project.schemas) {
      if (schema.library_origin || schema.id === asset.id || !schema.content) continue;
      if ([...schema.content.matchAll(/(?:schemaLocation|["']\$ref["'])\s*[=:]\s*["']([^"'#]+)/g)].some(match => files.has(file(match[1].trim())))) results.push({
        key: JSON.stringify(["schema-import", schema.id]), name: schema.name, kind: "Schema",
        detail: `${schema.package_path || "Default"} · imports it`, location: {kind: "schema", id: schema.id}});
    }
  }
  if (target.kind === "schema" || target.kind === "property") {
    for (const schema of project.schemas.filter(item => !item.library_origin)) {
      const content = schema.content?.trimStart();
      if (!content?.startsWith("{") || !content.includes('"dataFormat"')) continue;
      try {
        const document = JSON.parse(content);
        if (document?.dataFormat && typeof document.dataFormat === "object") add({
          key: JSON.stringify(["data-format", schema.id]), name: schema.name, kind: "Data Format",
          location: {kind: "schema", id: schema.id},
        }, {dataFormat: document.dataFormat, inputMappings: document.inputMappings}, "", schema.package_path || "Default");
      } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
      }
    }
  }
  return results;
}
