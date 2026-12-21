import { studioEnvironmentEnabled, activityReferenceName, resolveWorkspaceSubtask, type NamedPackageObject } from "./studioObjectName";
import { activityMappingRules, dataComposeRuleList } from "./mapperLoopMappings";
import type { InputTarget } from "./inputTargetNavigation";
import type { StudioLocation, NavigationPackage } from "./studioNavigation";

export type AssetReferenceTarget = { kind: "task" | "resource" | "schema" | "property"; id: string };
type ActivityReferenceTarget = { kind: "activity"; taskId: string; id: string };
export type ReferenceTarget = AssetReferenceTarget | ActivityReferenceTarget;
export type SearchLocation = StudioLocation | { kind: "property"; key: string; environment: string } | { kind: "library" }
  | { kind: "inputMapping"; taskId: string; activityId: string; field?: InputTarget }
  | { kind: "transition"; taskId: string; id: string }
  | { kind: "group"; taskId: string; id: string };
type SearchAsset = NamedPackageObject & { type?: string; config?: object; content?: string; library_origin?: {alias: string; public: boolean} | null };
type Activity = { id: string; name: string; type: string; config: Record<string, unknown> };
type SearchTask = SearchAsset & { kind: string; activities: Activity[]; groups?: {id?: string; name: string; config: object}[];
  transitions?: {id: string; source: string; target?: string; condition?: unknown}[] };
export type SearchProject = {
  tasks: SearchTask[];
  resources: SearchAsset[];
  schemas: SearchAsset[];
  properties: Record<string, {key: string; value: unknown}[]>;
  active_environment: string;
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
export const projectSearchKinds = ["Task", "Activity", "Folder", "Connection", "Schema", "Property"];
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
        location: item.library_origin ? {kind: "library"} : {kind, id: item.id}, target: {kind, id: item.id},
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
  }
  for (const [environment, properties] of Object.entries(project.properties)) {
    if (!studioEnvironmentEnabled(environment)) continue;
    for (const property of properties) results.push({
      key: JSON.stringify(["property", environment, property.key]), name: property.key, kind: "Property",
      detail: `${environment}.properties`, location: {kind: "property", environment, key: property.key},
      target: {kind: "property", id: property.key},
    });
  }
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
  const reserved = new Set(["activities", "input", "last", "vars", "properties", "tasks", "context", "attributes"]);
  const matches = (expression: string, condition: boolean) => {
    const references = condition
      ? /"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'|\$\{([^{}]+)\}/g
      : /\$\{([^{}]+)\}/g;
    return [...expression.matchAll(references)].some(([, reference]) => {
      const segments = reference?.trim().split(/[.\[]/) ?? [];
      return segments[0] === "activities" ? ids.has(segments[1]) && segments[2] === "output"
        : !reserved.has(segments[0]) && ids.has(segments[0]);
    });
  };
  const paths = (value: unknown, path: string, condition = false): string[] => {
    if (typeof value === "string") return matches(value, condition) ? [path] : [];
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
  for (const group of task.groups || []) add(group.name, "Group", group.id ? {kind: "group", taskId: task.id, id: group.id} :
    {kind: "task", id: task.id}, paths(group.config, ""));
  for (const edge of task.transitions || []) {
    const source = activityNames.get(edge.source) || edge.source;
    const destination = edge.target && (activityNames.get(edge.target) || edge.target);
    add(destination ? `${source} → ${destination}` : source, "Transition condition",
      {kind: "transition", taskId: task.id, id: edge.id}, paths(edge.condition, "condition", true));
  }
  return rows;
}

export function projectReferences(project: SearchProject, target: ReferenceTarget): ProjectSearchRow[] {
  if (target.kind === "activity") return activityReferences(project, target);
  const profiles = Object.entries(project.properties).filter(([name]) => studioEnvironmentEnabled(name)).map(([environment, entries]) =>
    [environment, new Map(entries.map(item => [item.key, item.value]))] as const);
  const results: ProjectSearchRow[] = [];
  const assets = target.kind === "resource" ? project.resources : target.kind === "schema" ? project.schemas : [];
  const asset = assets.find(item => item.id === target.id);
  const properties = /\$\{properties\.([^}]+)\}/g;

  const matchesSelector = (value: string) => {
    if (target.kind === "task") return resolveWorkspaceSubtask(project.tasks, value.trim())?.id === target.id;
    if (value === target.id) return true;
    return target.kind === "schema" && asset?.name === value &&
      !assets.some(item => item.id === value && item.id !== target.id) &&
      assets.filter(item => item.name === value).length === 1;
  };
  const scan = (config: unknown, path: string, matches: Set<string>) => {
    if (typeof config === "string") {
      if (target.kind === "property") {
        if ([...config.matchAll(properties)].some(match => match[1] === target.id)) matches.add(path);
        return;
      }
      const field = path.slice(path.lastIndexOf(".") + 1).toLowerCase();
      const selector = target.kind === "task" ? /^(?:dynamic)?taskid$/ :
        target.kind === "resource" ? /(?:resourceid|connectionid|managerid)$/ :
        /(?:schemaid|formatassetid|dataformatid)$/;
      if (!selector.test(field)) return;
      if (matchesSelector(config)) matches.add(path);
      const key = /^\$\{properties\.([^}]+)\}$/.exec(config)?.[1];
      if (key) {
        const environments = profiles.filter(([, values]) => {
          const value = values.get(key);
          return typeof value === "string" && matchesSelector(value);
        }).map(([environment]) => environment);
        if (environments.length) matches.add(`${path} (${environments.join(", ")})`);
      }
    } else if (Array.isArray(config)) {
      for (const child of config) scan(child, path, matches);
    } else if (config && typeof config === "object") {
      for (const [field, child] of Object.entries(config)) scan(child, path ? `${path}.${field}` : field, matches);
    }
  };

  const add = (row: Omit<ProjectSearchRow, "detail">, config: unknown, path: string, context: string) => {
    const matches = new Set<string>();
    scan(config, path, matches);
    if (matches.size) results.push({...row, detail: [context, ...matches].filter(Boolean).join(" · ")});
  };
  for (const task of project.tasks.filter(item => !item.library_origin)) {
    for (const activity of task.activities) add({
      key: JSON.stringify([task.id, activity.id]), name: activity.name, kind: "Activity",
      location: {kind: "task", id: task.id, activityId: activity.id},
    }, activity.config, "", assetPath(task));
    for (const [index, group] of (task.groups || []).entries()) add({
      key: JSON.stringify([task.id, "group", index]), name: group.name, kind: "Group",
      location: {kind: "task", id: task.id},
    }, group.config, "", assetPath(task));
    for (const edge of task.transitions || []) add({
      key: JSON.stringify([task.id, "transition", edge.id]), name: "Transition condition", kind: "Transition",
      location: {kind: "task", id: task.id, activityId: edge.source},
    }, edge.condition, "condition", assetPath(task));
  }
  for (const resource of project.resources.filter(item => !item.library_origin)) add({
    key: JSON.stringify(["connection", resource.id]), name: resource.name, kind: "Connection",
    location: {kind:"resource", id:resource.id},
  }, resource.config, "", resource.package_path || "Default");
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

/** Warn before Project Explorer removes a task, connection or schema that is
 * still used. References inside the removed task itself are not counted. */
export function removalWarning(project: SearchProject, target: AssetReferenceTarget): string {
  const rows = projectReferences(project, target).filter(row =>
    target.kind !== "task" || !("id" in row.location) || row.location.kind !== "task" || row.location.id !== target.id);
  if (!rows.length) return "";
  const names = [...new Set(rows.map(row => row.kind === "Connection" || row.kind === "Data Format" ? row.name : `${row.name} (${row.detail.split(" · ")[0]})`))];
  const listed = names.slice(0, 5).join(", ") + (names.length > 5 ? ` and ${names.length - 5} more` : "");
  return `It is used in ${rows.length} place${rows.length === 1 ? "" : "s"}: ${listed}. Removing it leaves ${rows.length === 1 ? "that reference" : "those references"} broken.`;
}
