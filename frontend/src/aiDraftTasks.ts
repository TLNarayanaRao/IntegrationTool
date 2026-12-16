import { resolveWorkspaceSubtask, studioNameKey, studioObjectName, workspaceNameConflict } from "./studioObjectName";
import type { Project, Task } from "./main";

type WorkspaceAssets = Pick<Project, "tasks" | "resources" | "schemas">;
type Schema = Project["schemas"][number];

export function mergeAiSuites(current: Project, generated: Partial<Project>, added: Task[]) {
  const suites = {...current.test_suites};
  const taskIds = new Map(generated.tasks?.map((task, i) => [task.id, added[i].id]));
  const rebind = (row: Record<string, unknown>): Record<string, unknown> => typeof row.task === 'string'
    ? {...row, task: taskIds.get(row.task) ?? row.task} : {...row};
  for (const [title, suite] of Object.entries(generated.test_suites ?? {})) {
    if (!Array.isArray(suite.cases)) continue;
    const used = new Set(Object.keys(suites).map(name => name.toLowerCase()));
    let name = title;
    for (let i = 2; used.has(name.toLowerCase()); i++) name = `${title} ${i}`;
    suites[name] = {...suite, cases: suite.cases.map(item => {
      const next = rebind(item);
      for (const key of ['mocks', 'assertions', 'verify', 'verifyOrder']) {
        const rows = next[key];
        if (Array.isArray(rows)) next[key] = rows.map(rebind);
      }
      return next;
    })};
  }
  if (Object.keys(suites).length > 32 || new TextEncoder().encode(JSON.stringify(suites)).length > 4 * 1024 * 1024) {
    throw new Error('The generated tests exceed the project suite limit. Save a suite separately and free space before applying.');
  }
  return suites;
}

export function reuseAiDraftSchemas(existing: Schema[], generated: Schema[], aliases: Map<string, string>): Schema[] {
  const key = (schema: Schema) => {
    let path = (schema.source_path || schema.name).replaceAll("\\", "/");
    try { path = decodeURIComponent(path); } catch { /* The original path remains usable for diagnostics. */ }
    if (!/\.(xsd|json|schema)$/i.test(path)) return "";
    const parts: string[] = [];
    for (const part of path.split("/")) {
      if (part === "..") parts.pop();
      else if (part && part !== ".") parts.push(part);
    }
    return parts.join("/");
  };
  const byPath = new Map<string, Schema[]>();
  for (const schema of existing) {
    const path = key(schema);
    if (path) byPath.set(path, [...(byPath.get(path) ?? []), schema]);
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

/** Allocate all identities before rebinding calls so forward references survive. */
export function appendAiDraftTasks(workspace: WorkspaceAssets, generated: Task[], destination: string): Task[] {
  const reservedIds = new Set(workspace.tasks.flatMap(item => [
    item.id, item.name, `${item.package_path || "Default"}/${item.name}`,
  ]).map(studioNameKey));
  const reservedNames = new Set(workspace.tasks.flatMap(item => [item.name, item.id]).map(studioNameKey));
  const ids = new Map<string, string>();
  const named = generated.map(item => {
    const baseId = item.id;
    let id = baseId;
    for (let suffix = 2; reservedIds.has(studioNameKey(id)); suffix++) id = `${baseId}-${suffix}`;
    reservedIds.add(studioNameKey(id));
    reservedNames.add(studioNameKey(id));
    ids.set(item.id, id);
    return { ...item, id, package_path: destination };
  }).map(item => {
    const baseName = studioObjectName(item.name) || "Generated-Task";
    let name = baseName;
    for (let suffix = 2; (reservedNames.has(studioNameKey(name)) && studioNameKey(name) !== studioNameKey(item.id)) ||
        workspaceNameConflict(workspace, name, destination); suffix++) {
      name = `${baseName}-${suffix}`;
    }
    reservedNames.add(studioNameKey(name));
    return { ...item, name };
  });

  const remap = (reference: unknown) => {
    if (typeof reference !== "string" || reference.includes("${")) return reference;
    const task = resolveWorkspaceSubtask(generated, reference.trim());
    return task ? ids.get(task.id)! : reference;
  };
  return named.map(task => ({
    ...task,
    activities: task.activities.map(activity => {
      if (activity.type !== "call_task") return activity;
      const { config } = activity;
      return { ...activity, config: {
        ...config,
        ...(config.taskId !== undefined && { taskId: remap(config.taskId) }),
        ...(config.dynamicTaskId !== undefined && { dynamicTaskId: remap(config.dynamicTaskId) }),
      } };
    }),
  }));
}
