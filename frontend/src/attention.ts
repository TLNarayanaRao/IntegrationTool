import { resolveConnection, type CheckedConnection } from "./connectionChecks";
import { executionReadiness, type LaunchProject, type LaunchTask } from "./executionSetup";
import { declaredProperties, propertyReferences } from "./propertyNames";
import type { ValidationIssue } from "./ValidationReview";

/** Something the developer still has to set up. `blocking` items make a run fail. */
export type AttentionItem = ValidationIssue & { blocking: boolean; area: string };

type Field = { key: string; label: string; required?: boolean };
type Activity = LaunchTask["activities"][number];
type Library = { alias: string; library: { name: string; version: string }; requires_republish?: boolean; profile_defaults?: { key: string; required?: boolean }[] };
export type AttentionProject = LaunchProject & { active_environment: string; libraries?: Library[] };
export type AttentionRules<P> = {
  /** The findings of Validate Project, so both windows always agree. */
  validate: (project: P) => ValidationIssue[];
  /** Labels of the empty required fields, by the connection editor's own rules. */
  missingFields: (connection: CheckedConnection) => string[];
  activityFields: (activity: Activity) => Field[];
};

// Reported by the validator already, or given a default by the runtime when left empty.
const optional = (activity: Activity, key: string) => ["resourceId", "taskId", "query", "namespace"].includes(key)
  || key === "port" && String(activity.config.operation).startsWith("mqtt_");
/** An unmapped Parse reads the previous step's output, so it still runs. */
const readsPrevious = (project: AttentionProject, { category, taskId, activityId, message }: ValidationIssue) => {
  if (category !== "Input mapping" || !message.includes(": Required input is missing.")) return false;
  const activity = project.tasks.find(task => task.id === taskId)?.activities.find(item => item.id === activityId);
  return !!activity && ["json", "xml"].includes(activity.type) && activity.config.operation === "parse";
};
const blank = (value: unknown) => value == null || typeof value === "string" && !value.trim();
const list = (names: string[]) => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;

export function scanAttention<P extends AttentionProject>(project: P, environment: string, rules: AttentionRules<P>): AttentionItem[] {
  const items: AttentionItem[] = [];
  const tasks = project.tasks.filter(task => !task.library_origin);
  const taskNames = new Map(tasks.map(task => [task.id, task.name]));

  for (const issue of rules.validate({ ...project, active_environment: environment })) {
    const { target, category, severity } = issue;
    // Packaging and the other environments do not affect this run.
    if (category === "Packaging" || category === "Properties") continue;
    if (target?.kind === "properties" && target.id !== environment) continue;
    const values = target?.kind === "properties";
    // Library settings are listed with their library below.
    if (values && issue.message.startsWith("library.")) continue;
    items.push({ ...issue, blocking: values || severity === "error" && !readsPrevious(project, issue),
      area: values ? "Environment values" : target?.kind === "resource" ? "Connections" : issue.taskId && taskNames.get(issue.taskId) || "Project" });
  }

  for (const task of tasks) for (const activity of task.activities) {
    const missing = rules.activityFields(activity).filter(field => field.required && !optional(activity, field.key)
      && blank(activity.config[field.key]) && blank((activity.config.inputMappings as Record<string, unknown> | undefined)?.[field.key]));
    if (missing.length) items.push({ id: `required-${task.id}-${activity.id}`, severity: "error", category: "Activity", blocking: true, area: task.name,
      message: `${activity.name} needs ${list(missing.map(field => field.label))}.`, remedy: "Fill this in on the activity's Configuration tab.", taskId: task.id, activityId: activity.id });
  }

  const properties = project.properties[environment] || [];
  const configured = JSON.stringify([tasks.map(task => [task.activities.map(item => item.config), task.groups?.map(item => item.config)]), properties.map(item => item.value)]);
  for (const connection of project.resources) {
    const origin = connection.library_origin as { alias: string } | null | undefined;
    const resolved = resolveConnection(connection, properties);
    // Properties that do not exist are already listed under Environment values.
    // The built-in memory broker needs no settings.
    const missing = resolved.missing.length || connection.config.mode === "memory" ? [] : rules.missingFields(resolved.resource);
    if (!missing.length) continue;
    if (origin) {
      items.push({ id: `connection-${connection.id}`, severity: "warning", category: "Library", blocking: false, area: `Library: ${origin.alias}`,
        message: `${connection.name} needs ${list(missing)}.`, remedy: `Fill in the library.${origin.alias} values in ${environment}.properties, or correct the connection in the library's own project.`,
        target: { kind: "resource", id: connection.id } });
      continue;
    }
    const used = configured.includes(JSON.stringify(connection.id));
    items.push({ id: `connection-${connection.id}`, severity: used ? "error" : "warning", category: "Connection", blocking: used, area: "Connections",
      message: `${connection.name} needs ${list(missing)}.`,
      remedy: used ? `Open the connection and enter a value, or fill in its ${environment} properties.` : "No task uses this connection yet. Complete it or remove it.",
      target: { kind: "resource", id: connection.id } });
  }

  const values = new Map(properties.map(item => [item.key, item.value]));
  for (const { alias, library, requires_republish, profile_defaults = [] } of project.libraries || []) {
    const warn = (id: string, message: string, remedy: string, target?: ValidationIssue["target"]) => items.push({ id: `library-${alias}-${id}`,
      severity: "warning", category: "Library", blocking: false, area: `Library: ${alias}`, message, remedy, target });
    if (requires_republish) warn("release", `${library.name} ${library.version} is an older release that cannot be exported.`, "Publish a new version from the library's own project and upgrade it here.");
    for (const { key, required } of profile_defaults) if (required && blank(values.get(key)))
      warn(key, `${key} ${values.has(key) ? "is empty in" : "is missing from"} ${environment}.properties.`, "The library uses this setting. Enter a value before calling its subtasks.", { kind: "properties", id: environment });
  }

  const empty = new Set(properties.filter(item => blank(item.value)).map(item => item.key));
  for (const key of new Set(propertyReferences(tasks.map(task => task.activities.map(item => item.config)), declaredProperties(project.properties)))) {
    if (empty.has(key)) items.push({ id: `empty-${environment}-${key}`, severity: "warning", category: "Property", blocking: false, area: "Environment values",
      message: `${key} is empty in ${environment}.properties.`, remedy: "Enter a value, or leave it if an empty value is intended.", target: { kind: "properties", id: environment } });
  }
  return items;
}

/** The findings that contain every word of the search, in the message, the advice or the task. */
export function attentionMatches(items: AttentionItem[], filter: string): AttentionItem[] {
  const words = filter.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return items;
  return items.filter(item => {
    const text = `${item.area} ${item.message} ${item.remedy}`.toLocaleLowerCase();
    return words.every(word => text.includes(word));
  });
}

/** Only what the chosen tasks, and the Subtasks they call, need in order to run. */
export function attentionForLaunch<P extends AttentionProject>(items: AttentionItem[], project: P, taskIds: string[], environment: string): AttentionItem[] {
  const chosen = project.tasks.filter(task => taskIds.includes(task.id));
  if (!chosen.length) return [];
  const scope = executionReadiness(project, chosen, environment);
  const tasks = new Set(scope.taskIds), connections = new Set(scope.connections.map(item => item.id)), missing = scope.propertyFindings.map(item => item.key);
  return items.filter(({ blocking, taskId, target, message }) => blocking && (taskId ? tasks.has(taskId)
    : target?.kind === "resource" ? connections.has(target.id)
    : target?.kind === "properties" ? missing.some(key => message.startsWith(`${key} `)) : false));
}
