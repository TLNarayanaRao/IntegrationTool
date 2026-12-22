// Report project objects nothing refers to: connections, schemas, environment
// properties and Subtasks. It is deliberately conservative: an object is only
// reported when Find References finds no configured reference AND its id (or
// property key) is not mentioned anywhere else in the project, so dynamic or
// expression-built references are not reported as unused.
import { projectReferences, type ProjectSearchRow, type SearchProject } from "./projectSearch";
import { studioEnvironmentEnabled } from "./studioObjectName";

const RUNTIME_SETTINGS = /^(runtime|advanced)\./;

export type UnusedRow = ProjectSearchRow & { reason: string };
type Owned = { id: string; name: string; package_path?: string; library_origin?: unknown; kind?: string };

const quoted = (value: string) => JSON.stringify(value);
const path = (item: { package_path?: string; name: string }) => `${item.package_path || "Default"}/${item.name}`;

export function unusedItems(project: SearchProject): UnusedRow[] {
  const rows: UnusedRow[] = [];
  const tasks = project.tasks as unknown as Owned[];
  const resources = project.resources as unknown as Owned[];
  const schemas = project.schemas as unknown as Owned[];
  // Serialized objects, so "is this id mentioned outside itself" is one string search per object.
  const texts = [
    ...tasks.map(item => ({ owner: `task:${item.id}`, text: JSON.stringify(item) })),
    ...resources.map(item => ({ owner: `resource:${item.id}`, text: JSON.stringify(item) })),
    ...schemas.map(item => ({ owner: `schema:${item.id}`, text: JSON.stringify(item) })),
    { owner: "properties", text: JSON.stringify(project.properties || {}) },
    { owner: "project", text: JSON.stringify(Object.fromEntries(Object.entries(project as unknown as Record<string, unknown>)
      .filter(([key]) => !["tasks", "resources", "schemas", "properties", "active_task_id", "object_packages"].includes(key)))) },
  ];
  const mentioned = (needle: string, self: string) => texts.some(entry => entry.owner !== self && entry.text.includes(needle));

  for (const resource of resources.filter(item => !item.library_origin)) {
    const owner = `resource:${resource.id}`;
    if (projectReferences(project, { kind: "resource", id: resource.id }).length || mentioned(quoted(resource.id), owner)) continue;
    rows.push({ key: owner, name: resource.name, kind: "Connection", detail: resource.package_path || "Default",
      location: { kind: "resource", id: resource.id }, target: { kind: "resource", id: resource.id }, reason: "No activity, group, connection or property refers to it." });
  }
  for (const schema of schemas.filter(item => !item.library_origin)) {
    const owner = `schema:${schema.id}`;
    if (projectReferences(project, { kind: "schema", id: schema.id }).length || mentioned(quoted(schema.id), owner)) continue;
    // Schemas can import each other by name (XSD include/import, $ref).
    if (texts.some(entry => entry.owner !== owner && entry.owner.startsWith("schema:") && entry.text.includes(schema.name))) continue;
    rows.push({ key: owner, name: schema.name, kind: "Schema", detail: schema.package_path || "Default",
      location: { kind: "schema", id: schema.id }, target: { kind: "schema", id: schema.id }, reason: "No activity, variable, data format or other schema uses it." });
  }
  for (const task of tasks.filter(item => !item.library_origin && item.kind === "subtask")) {
    const owner = `task:${task.id}`;
    const external = projectReferences(project, { kind: "task", id: task.id }).filter(row =>
      !("id" in row.location) || row.location.kind !== "task" || row.location.id !== task.id);
    if (external.length || mentioned(quoted(task.id), owner) || mentioned(quoted(path(task)), owner)) continue;
    rows.push({ key: owner, name: task.name, kind: "Task", detail: `${task.package_path || "Default"} · Subtask`,
      location: { kind: "task", id: task.id }, target: { kind: "task", id: task.id }, reason: "No Call Task activity calls it." });
  }
  const keys = new Map<string, string[]>();
  for (const [environment, properties] of Object.entries(project.properties || {})) {
    if (!studioEnvironmentEnabled(environment)) continue;
    for (const property of properties) keys.set(property.key, [...(keys.get(property.key) || []), environment]);
  }
  for (const [key, environments] of [...keys].sort(([a], [b]) => a.localeCompare(b))) {
    // runtime.* and advanced.* are environment settings the runtime reads itself (log folder, retry and group defaults).
    if (RUNTIME_SETTINGS.test(key)) continue;
    if (projectReferences(project, { kind: "property", id: key }).length) continue;
    // Any mention outside the properties files (getModuleProperty('key'), scripts, built expressions) counts as used.
    if (texts.some(entry => entry.owner !== "properties" && entry.text.includes(key))) continue;
    rows.push({ key: `property:${key}`, name: key, kind: "Property", detail: environments.map(name => `${name}.properties`).join(", "),
      location: { kind: "property", key, environment: environments[0] }, target: { kind: "property", id: key }, reason: "No setting, mapping or expression reads it." });
  }
  return rows;
}
