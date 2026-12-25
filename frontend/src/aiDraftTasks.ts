import { mapMcpTools, studioNameKey, studioObjectName } from "./studioObjectName";
import type { Project, Task } from "./main";

type WorkspaceAssets = Pick<Project, "tasks" | "resources" | "schemas">;
type Schema = Project["schemas"][number];

// Check the proposal before schema reuse, connection binding or task replacement
// can collapse two different objects into the same alias.
export function validateAiDraftIds(draft: Partial<WorkspaceAssets>) {
  for (const [kind, rows] of [["task", draft.tasks], ["connection", draft.resources], ["schema", draft.schemas]] as const) {
    const seen = new Set<string>();
    for (const row of rows ?? []) {
      const key = studioNameKey(row.id || "");
      if (!key || seen.has(key)) throw new Error(`Generated ${kind} IDs must be present and unique. Check “${row.id}” before applying.`);
      seen.add(key);
    }
  }
}

export function mergeAiSuites(current: Project, generated: Partial<Project>, added: Task[]) {
  const suites: NonNullable<Project['test_suites']> = Object.assign(Object.create(null), current.test_suites);
  const taskIds = new Map(generated.tasks?.map((task, i) => [task.id, added[i].id]));
  const rebind = (row: Record<string, unknown>): Record<string, unknown> => typeof row.task === 'string'
    ? {...row, task: taskIds.get(row.task) ?? row.task} : {...row};
  for (const [title, suite] of Object.entries(generated.test_suites ?? {})) {
    if (!Array.isArray(suite.cases)) continue;
    const used = new Set(Object.keys(suites).map(name => name.toLowerCase()));
    let name = title;
    for (let i = 2; used.has(name.toLowerCase()); i++) {
      const suffix = ' ' + i;
      name = Array.from(title).slice(0, 120 - suffix.length).join('').trimEnd() + suffix;
    }
    suites[name] = {...suite, cases: suite.cases.map(item => {
      const next = rebind(item);
      for (const key of ['mocks', 'assertions', 'verify', 'verifyOrder']) {
        const rows = next[key];
        if (Array.isArray(rows)) next[key] = rows.map(rebind);
      }
      return next;
    })};
  }
  // Renamed task IDs can push an otherwise valid generated suite over
  // the server's individual byte limit. Check the final, rebound cases.
  const encoder = new TextEncoder();
  let total = 0;
  for (const [name, suite] of Object.entries(suites)) {
    const bytes = encoder.encode(JSON.stringify(suite)).length;
    if (bytes > 1024 * 1024) throw new Error(`Test suite “${name}” exceeds 1 MiB. Split it before applying.`);
    total += bytes;
  }
  if (Object.keys(suites).length > 32 || total > 4 * 1024 * 1024) {
    throw new Error('The generated tests exceed the project suite limit. Save a suite separately and free space before applying.');
  }
  return suites;
}

export function reuseAiDraftSchemas(existing: Schema[], generated: Schema[], aliases: Map<string, string>): Schema[] {
  const key = (schema: Schema) => {
    let path = (schema.source_path || schema.name).replaceAll("\\", "/");
    try { path = decodeURIComponent(path); } catch { /* The original path remains usable for diagnostics. */ }
    if (!/\.(xsd|json|xml|schema)$/i.test(path)) return "";
    const parts: string[] = [];
    for (const part of path.split("/")) {
      if (part === "..") parts.pop();
      else if (part && part !== ".") parts.push(part);
    }
    // Unqualified filenames belong to their package. Explicit source
    // paths retain their document-relative import semantics.
    if (!schema.source_path && schema.package_path && studioNameKey(schema.package_path) !== "default")
      return schema.package_path + "/" + parts.join("/");
    return parts.join("/");
  };
  const byPath = new Map<string, Schema[]>();
  for (const schema of existing) {
    const path = key(schema);
    if (!path) continue;
    const matches = byPath.get(path);
    if (matches) matches.push(schema);
    else byPath.set(path, [schema]);
  }
  const generatedPaths = new Set<string>();
  return generated.filter(schema => {
    const path = key(schema);
    if (!path) return true;
    const matches = byPath.get(path) ?? [];
    if (!/\.xsd$/i.test(path)) {
      const identical = matches.filter(item => item.content === schema.content);
      if (identical.length !== 1) return true;
      aliases.set(schema.id, identical[0].id);
      return false;
    }
    if (generatedPaths.has(path)) throw new Error(`The generated design uses the XSD path “${path}” more than once.`);
    generatedPaths.add(path);
    if (!matches.length) return true;
    if (matches.length !== 1 || matches[0].content !== schema.content) {
      throw new Error(`The XSD path “${path}” conflicts with another project schema. Use a distinct schema path or the existing XSD.`);
    }
    aliases.set(schema.id, matches[0].id);
    return false;
  });
}

// Apply aliases only to configuration selectors, never to a business
// document whose field happens to be called resourceId or schemaId.
export function rebindAiAssets(value: unknown, resources: Map<string, string>, schemas: Map<string, string>, field = ""): any {
  if (typeof value === "string") {
    if (/(?:resource|connection|manager)id$/i.test(field)) return resources.get(value) ?? value;
    if (/(?:schema_?id|formatassetid|dataformatid)$/i.test(field)) return schemas.get(value) ?? value;
  }
  if (Array.isArray(value)) return value.map(item => rebindAiAssets(item, resources, schemas, field));
  if (value && typeof value === "object") {
    if (["payload", "mappings", "properties", "lookupTables", "testCases", "value"].includes(field)) return value;
    return Object.fromEntries(Object.entries(value).map(([key, child]) => [
      key, field === "inputMappings" && (key.includes(".") || typeof child !== "string")
        ? child : rebindAiAssets(child, resources, schemas, key),
    ]));
  }
  return value;
}

/** Allocate all identities before rebinding calls so forward references survive. */
export function appendAiDraftTasks(workspace: WorkspaceAssets, generated: Task[], destination: string, replace?: Task): Task[] {
  const reservedIds = new Set(workspace.tasks.flatMap(item => [
    item.id, item.name, `${item.package_path || "Default"}/${item.name}`,
  ]).map(studioNameKey));
  const reservedNames = new Set(workspace.tasks.flatMap(item => [item.name, item.id]).map(studioNameKey));
  const destinationKey = studioNameKey(destination);
  const localNames = new Set([...workspace.resources, ...workspace.schemas]
    .filter(item => studioNameKey(item.package_path || "Default") === destinationKey)
    .map(item => studioNameKey(item.name)));
  const childIds = new Set<string>();
  const childNames = new Map<string, string | null>();
  const pathKey = (path: string) => path.split("/").map(studioNameKey).join("/");
  for (const child of generated) {
    if (child.kind !== "subtask") continue;
    childIds.add(child.id);
    for (const reference of [child.name, `${child.package_path || "Default"}/${child.name}`]) {
      const key = pathKey(reference);
      childNames.set(key, childNames.has(key) ? null : child.id);
    }
  }
  const ids = new Map<string, string>();
  if (replace) reservedNames.add(studioNameKey(replace.name));
  const named = generated.map((item, index) => {
    if (!item.id.trim() || ids.has(item.id)) throw new Error("Generated task IDs must be present and unique.");
    const baseId = replace && index === 0 ? replace.id : item.id;
    let id = baseId;
    for (let suffix = 2; reservedIds.has(studioNameKey(id)); suffix++) id = `${baseId}-${suffix}`;
    reservedIds.add(studioNameKey(id));
    reservedNames.add(studioNameKey(id));
    ids.set(item.id, id);
    return { ...item, id, package_path: destination };
  }).map((item, index) => {
    if (replace && index === 0) return { ...item, name: replace.name };
    const baseName = studioObjectName(item.name) || "Generated-Task";
    let name = baseName;
    for (let suffix = 2; (reservedNames.has(studioNameKey(name)) && studioNameKey(name) !== studioNameKey(item.id)) ||
        localNames.has(studioNameKey(name)); suffix++) {
      name = `${baseName}-${suffix}`;
    }
    reservedNames.add(studioNameKey(name));
    return { ...item, name };
  });

  const remap = (reference: unknown) => {
    if (typeof reference !== "string" || reference.includes("${")) return reference;
    const value = reference.trim();
    if (!value) return reference;
    if (childIds.has(value)) return ids.get(value)!;
    const childId = childNames.get(pathKey(value));
    if (childId === null) throw new Error(`Ambiguous generated Sub Task “${value}”. Use its ID or package path.`);
    return childId ? ids.get(childId)! : reference;
  };
  // Keep task paths aligned with calls when appending a second copy.
  const paths = <T,>(value: T): T => {
    if (typeof value === "string") {
      if (value.startsWith("__mina_constant__:")) return value;
      return value.replace(/(\$\{tasks\.)([^.[}]+)(?=[.[}])/g,
        (match, prefix, id) => ids.has(id) ? prefix + ids.get(id) : match) as T;
    }
    if (Array.isArray(value)) return value.map(paths) as T;
    if (value && typeof value === "object")
      return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, paths(item)])) as T;
    return value;
  };
  return named.map(task => ({
    ...task,
    activities: task.activities.map(activity => {
      const config = paths(activity.config);
      if (config.operation === "mcp_server" && typeof config.mcpTools === "string") return { ...activity, config: { ...config,
        mcpTools: mapMcpTools(config.mcpTools, task => String(remap(task))) } };
      if (activity.type !== "call_task") return { ...activity, config };
      return { ...activity, config: {
        ...config,
        ...(config.taskId !== undefined && { taskId: remap(config.taskId) }),
        ...(config.dynamicTaskId !== undefined && { dynamicTaskId: remap(config.dynamicTaskId) }),
      } };
    }),
    ...(task.groups && { groups: task.groups.map(group => ({ ...group, config: paths(group.config) })) }),
    ...(task.transitions && { transitions: task.transitions.map(edge => ({ ...edge, condition: paths(edge.condition) })) }),
  }));
}
