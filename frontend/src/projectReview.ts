// MINA Review: reads a whole application and lists what is wrong with it and
// what could be better. It brings together the checks of Validate Project,
// Attention, Failure Handling, External Systems, Unused Items and Call Map, and
// adds rules no other window has. Pure and offline: nothing is changed or sent
// anywhere, and the value of a secret is never part of a finding.
import { scanAttention, type AttentionProject, type AttentionRules } from "./attention";
import { declaredProperties, propertyReferences } from "./propertyNames";
import { callMap, callMapPath, callOf, type CallMapTask } from "./callMap";
import { callPropertyRows, readProperties, receivedProperties } from "./callProperties";
import { compareEnvironments, type EnvironmentProperty } from "./environmentCompare";
import { externalSystems, type SystemProject } from "./externalSystems";
import { failureHandling, type FailureProject } from "./failureHandling";
import { propertyReview } from "./propertyReview";
import { retrySettings } from "./resilienceScenarios";
import { starterMode, taskEntryActivities } from "./taskEntry";
import { studioEnvironmentEnabled } from "./studioObjectName";
import { unusedItems } from "./unusedItems";
import type { SearchLocation, SearchProject } from "./projectSearch";
import type { ValidationIssue } from "./ValidationReview";

type Config = Record<string, any>;
type Activity = { id: string; name: string; type: string; config: Config };
type Group = { id: string; name: string; type: string; config: Config; member_activity_ids: string[]; parent_group_id?: string | null };
type Edge = { id: string; source: string; target: string; type?: string; label?: string };
type Task = Omit<CallMapTask, "activities"> & { activities: Activity[]; transitions: Edge[]; groups?: Group[]; library_origin?: unknown };
type Connection = { id: string; name: string; type: string; config: Config; package_path?: string; library_origin?: unknown };
type Field = { key: string; label: string; password?: boolean; when?: (config: any) => boolean };
export type ReviewProject = {
  id: string; name: string; active_environment: string; tasks: Task[]; resources: Connection[]; schemas: { id: string; name: string; package_path?: string }[];
  properties: Record<string, EnvironmentProperty[]>; test_suites?: Record<string, any>; files?: { folder: string; name: string }[];
};
export type ReviewRules = AttentionRules<any> & { connectionFields: (type: string) => Field[] };

/** fix: the application fails, cannot be packaged, or exposes a secret.
 * check: it runs, but probably not as intended. tip: an improvement. */
export type ReviewLevel = "fix" | "check" | "tip";
export const reviewLevels: Record<ReviewLevel, string> = { fix: "Must fix", check: "Should check", tip: "Suggestion" };
export const reviewAreas = ["Mappings", "Properties", "Task flow", "Activities", "Failure handling", "Connections", "Security", "Environments", "Performance", "Maintenance", "Tests", "Project"] as const;
export type ReviewArea = typeof reviewAreas[number];
export type ReviewFinding = {
  id: string; level: ReviewLevel; area: ReviewArea;
  /** The heading it is listed under: findings with the same cause belong together. */
  title: string; message: string; remedy: string; where: string;
  /** One of them opens the place to correct it. */
  issue?: ValidationIssue; location?: SearchLocation;
};
export type ReviewGroup = { key: string; level: ReviewLevel; area: ReviewArea; title: string; findings: ReviewFinding[] };
export type Review = { findings: ReviewFinding[]; tasks: number; activities: number; connections: number };

const LARGE_TASK = 40;
// Settings that name a file, folder, queue or topic. The engine fills in ${properties.x} inside their text, but no step value.
const NAMED_PLACES = { types: ["file", "ftp", "sftp", "ems", "jms", "kafka", "pubsub", "amqp"], fields: ["path", "destination", "remotePath", "localPath", "topic", "queue", "subscription"] };
const flag = (value: unknown) => ["true", "1", "yes", "on"].includes(String(value ?? "").trim().toLowerCase());
const off = (value: unknown) => ["false", "0", "no", "off"].includes(String(value ?? "").trim().toLowerCase());
const isProduction = (name: string) => !studioEnvironmentEnabled(name);
const listed = (names: string[], limit = 5) => names.length > limit ? `${names.slice(0, limit).join(", ")} and ${names.length - limit} more` : names.join(", ");
const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
const bound = (value: unknown) => typeof value === "string" ? /^\$\{(?:properties\.([^}]+)|(connections\.[^}]+))\}$/.exec(value.trim())?.slice(1).find(Boolean) : undefined;
const CONSTANT = "__mina_constant__:";

const loopedCalls = "Subtasks that call themselves again";
const areaOf = (issue: ValidationIssue): ReviewArea => {
  if (["Input mapping", "DataCompose", "Transform"].includes(issue.category)) return "Mappings";
  if (["Properties", "Property mapping", "Property"].includes(issue.category)) return "Properties";
  if (["Connection", "Connections"].includes(issue.category)) return "Connections";
  if (["Flow", "Transition", "Loop", "Task", "Scheduler"].includes(issue.category)) return "Task flow";
  if (issue.category === "Security") return "Security";
  return issue.taskId && issue.category !== "Project Explorer" ? "Activities" : "Project";
};
const issueTitles: Record<string, string> = { "Input mapping": "Input mapping problems", DataCompose: "Unfinished DataCompose mappings", Transform: "Unfinished transform scripts",
  Flow: "Task flow problems", Transition: "Transition problems", Loop: "Loop problems", Task: "Calls to a missing Subtask", Activity: "Activities that are not complete",
  Connection: "Connections that are not complete", Connections: "Activities without a connection", Library: "Integration library settings",
  "Project Explorer": "Names used twice", Packaging: "Packaging details", Installation: "Protocols not installed on this computer" };

/** SQL without comments and text values, so a word inside them is not read as a clause. */
const plainSql = (sql: string) => sql.replace(/'(?:[^']|'')*'|\/\*[\s\S]*?\*\/|--[^\n]*/g, part => part[0] === "'" ? "''" : " ");

export function reviewProject(project: ReviewProject, rules: ReviewRules): Review {
  const findings: ReviewFinding[] = [];
  const add = (finding: Omit<ReviewFinding, "id">) => findings.push({ ...finding, id: `review-${findings.length}` });
  const tasks = project.tasks.filter(task => !task.library_origin);
  const connections = project.resources.filter(item => !item.library_origin);
  const environments = Object.keys(project.properties);
  const values = new Map(environments.map(name => [name, new Map(project.properties[name].map(item => [item.key, item]))]));
  const declared = declaredProperties(project.properties);
  const active = values.get(project.active_environment) || new Map<string, EnvironmentProperty>();
  const activeValues = Object.fromEntries([...active].map(([key, item]) => [key, item.value]));
  const at = (task: Task, activity?: Activity): SearchLocation => ({ kind: "task", id: task.id, ...(activity && { activityId: activity.id }) });
  const place = (task: Task, activity?: Activity) => [callMapPath(task), activity?.name].filter(Boolean).join(" / ");
  const connectionPlace = (item: Connection) => `${item.package_path || "Default"}/${item.name}`;

  reuseChecks();
  otherEnvironments();
  for (const task of tasks) { branches(task); mappingsFromSkippedSteps(task); swallowedErrors(task); activityRules(task); starterRules(task); }
  failures();
  connectionRules();
  addresses();
  callerProperties();
  maintenance();
  tests();
  const order = Object.keys(reviewLevels);
  findings.sort((a, b) => order.indexOf(a.level) - order.indexOf(b.level) || reviewAreas.indexOf(a.area) - reviewAreas.indexOf(b.area));
  return { findings, tasks: tasks.length, activities: tasks.reduce((total, task) => total + task.activities.length, 0), connections: connections.length };

  /** Validate Project and Attention, so all three windows agree. */
  function reuseChecks() {
    const issues = rules.validate(project);
    const where = (issue: ValidationIssue) => {
      const { target, taskId, activityId } = issue, task = project.tasks.find(item => item.id === taskId);
      if (target?.kind === "properties") return `${target.id}.properties`;
      if (target?.kind === "resource") { const item = project.resources.find(entry => entry.id === target.id); return item ? connectionPlace(item) : ""; }
      if (target?.kind === "schema") return project.schemas.find(entry => entry.id === target.id)?.name || "";
      if (!task) return target?.kind === "packaging" ? "Packaging" : project.name;
      const edge = target?.kind === "transition" ? task.transitions.find(item => item.id === target.id) : undefined;
      const name = (id: string) => task.activities.find(item => item.id === id)?.name || id;
      return edge ? `${place(task)} / ${name(edge.source)} → ${name(edge.target)}` : place(task, task.activities.find(item => item.id === activityId));
    };
    for (const item of scanAttention(project as unknown as AttentionProject, project.active_environment, { ...rules, validate: () => issues })) {
      if (item.category === "Property mapping" || item.category === "Property") continue; // propertyReview looks at every environment
      add({ level: item.blocking ? "fix" : "check", area: areaOf(item), title: item.id.startsWith("recursive-call-") ? loopedCalls : issueTitles[item.category] || item.category,
        message: item.message, remedy: item.remedy, where: where(item), issue: item });
    }
    for (const issue of issues.filter(item => item.category === "Packaging"))
      add({ level: "check", area: "Project", title: issueTitles.Packaging, message: issue.message, remedy: issue.remedy, where: where(issue), issue });
    // One line per environment, not one per property.
    for (const environment of environments) {
      const keys = (prefix: string) => issues.filter(item => item.id.startsWith(`${prefix}-${environment}-`) && item.target?.kind === "properties" && item.target.id === environment)
        .map(item => item.id.slice(prefix.length + environment.length + 2));
      const used = [...new Set(keys("mapping"))], other = keys("property").filter(key => !used.includes(key));
      const issue: ValidationIssue = { id: environment, severity: "error", category: "Properties", message: "", remedy: "", target: { kind: "properties", id: environment } };
      if (other.length) add({ level: "tip", area: "Environments", title: "Environments do not have the same properties", where: `${environment}.properties`, issue,
        message: `${environment} does not have ${plural(other.length, "property", "properties")} that local has: ${listed(other)}.`, remedy: "Add them, or remove them everywhere if nothing uses them." });
    }
  }

  /** Attention looks at the open environment only. A go-live needs the others too. */
  function otherEnvironments() {
    const configured = JSON.stringify(tasks.map(task => [task.activities.map(item => item.config), task.groups?.map(item => item.config)]));
    for (const connection of connections) {
      if (connection.config.mode === "memory" || !configured.includes(JSON.stringify(connection.id))) continue;
      const missing = new Map<string, string[]>();
      for (const environment of environments) {
        if (environment === project.active_environment) continue;
        const profile = values.get(environment)!;
        let undefinedProperty = false;
        const config = Object.fromEntries(Object.entries(connection.config).map(([key, value]) => {
          const name = bound(value);
          if (name && !profile.has(name)) undefinedProperty = true;
          return [key, name ? profile.get(name)?.value : value];
        }));
        const fields = undefinedProperty ? [] : rules.missingFields({ ...connection, config });
        if (fields.length) missing.set(fields.join(", "), [...missing.get(fields.join(", ")) || [], environment]);
      }
      for (const [fields, names] of missing) add({ level: "check", area: "Connections", title: "Connections not ready in other environments", where: connectionPlace(connection),
        message: `${connection.name} has no ${fields} in ${names.join(", ")}.`, remedy: `Fill in the values in ${names.map(name => `${name}.properties`).join(", ")} before you deploy there.`,
        location: { kind: "resource", id: connection.id } });
    }
    for (const row of compareEnvironments(project.properties, environments)) if (row.status === "type")
      add({ level: "tip", area: "Environments", title: "Properties with a different type per environment", where: row.key, message: `${row.key} is ${row.types.join(" in one environment and ")} in another.`,
        remedy: "Use one type, so expressions behave the same everywhere.", location: { kind: "property", key: row.key, environment: environments.find(name => values.get(name)!.has(row.key))! } });
  }

  /** Name/value properties of a Call Sub Task: what is read must be sent, what is sent should be read. */
  function callerProperties() {
    const sameName = (read: string, sent: string) => read === sent || read.startsWith(`${sent}.`) || read.startsWith(`${sent}[`);
    for (const task of tasks) {
      const read = readProperties(task), sent = receivedProperties(task, project.tasks);
      const missing = sent.complete ? read.names.filter(name => !sent.names.some(item => sameName(name, item))) : [];
      if (missing.length && (sent.calls || task.kind !== "subtask")) add({ level: "check", area: "Mappings", title: "Properties that no caller sends", where: place(task), location: at(task),
        message: `${task.name} reads ${listed(missing)} from \${context.properties}, but ${sent.calls ? "no Call Sub Task sends it" : "nothing calls this task"}, so the value is empty.`,
        remedy: "Add the property on the Call Sub Task's Input tab, correct its name, or map a fallback with coalesce." });
      if (task.kind !== "subtask" || read.whole) continue;
      const known = [...read.names, ...read.optional];
      const unread = sent.names.filter(name => !known.some(item => sameName(item, name)));
      const caller = unread.length ? tasks.flatMap(item => item.activities.map(activity => ({ item, activity }))).find(({ activity }) => activity.type === "call_task" &&
        callOf(project.tasks, activity).target?.id === task.id && callPropertyRows(activity.config.inputMappings).length) : undefined;
      if (caller) add({ level: "tip", area: "Mappings", title: "Properties that the Sub Task does not read", where: place(caller.item, caller.activity),
        location: { kind: "inputMapping", taskId: caller.item.id, activityId: caller.activity.id },
        message: `${listed(unread)} ${unread.length === 1 ? "is" : "are"} sent to ${task.name}, which never reads ${unread.length === 1 ? "it" : "them"}.`,
        remedy: `Read it in ${task.name} as \${context.properties.${unread[0]}}, or remove it from the call.` });
    }
  }

  function branches(task: Task) {
    for (const activity of task.activities) {
      const edges = task.transitions.filter(edge => edge.source === activity.id);
      if (!edges.some(edge => edge.type === "success_condition") || edges.some(edge => !edge.type || edge.type === "success" || edge.type === "success_no_match")) continue;
      add({ level: "check", area: "Task flow", title: "Conditions without an Otherwise path", where: place(task, activity), location: at(task, activity),
        message: `When no condition after ${activity.name} is true, the path stops there without an error.`,
        remedy: "Add a No matching condition transition, to an End, a log or an error, so unexpected data is noticed." });
    }
  }

  /** A mapping that reads an activity which some routes to it leave out. Only
   * reported when that is certain: the skipped activity is behind another
   * branch of the same decision and nothing else leads to it. */
  function mappingsFromSkippedSteps(task: Task) {
    const decisions = new Set(task.transitions.filter(edge => edge.type === "success_condition" || edge.type === "success_no_match").map(edge => edge.source));
    if (!decisions.size) return;
    const next = new Map<string, Edge[]>();
    for (const edge of task.transitions) next.set(edge.source, [...next.get(edge.source) || [], edge]);
    const reach = (starts: string[], without?: string) => {
      const seen = new Set(starts.filter(id => id !== without)), open = [...seen];
      while (open.length) for (const edge of next.get(open.pop()!) || []) if (edge.target !== without && !seen.has(edge.target)) { seen.add(edge.target); open.push(edge.target); }
      return seen;
    };
    const targets = new Set(task.transitions.map(edge => edge.target));
    const entries = task.activities.filter(item => !targets.has(item.id)).map(item => item.id);
    const byName = new Map(task.activities.flatMap(item => [[item.name, item], [item.id, item]] as [string, Activity][]));
    // Reachable without the decision: the activity can run whatever the decision says.
    const around = new Map([...decisions].map(id => [id, reach(entries, id)]));
    for (const reader of task.activities) for (const name of sourcesOf(reader.config)) {
      const source = byName.get(name);
      if (!source || source.id === reader.id) continue;
      for (const id of decisions) {
        const edges = next.get(id)!;
        if (source.id === id || around.get(id)!.has(source.id)) continue;
        const always = reach(edges.filter(edge => !edge.type || edge.type === "success").map(edge => edge.target));
        if (always.has(source.id) || !edges.some(edge => edge.type !== "error" && reach([edge.target]).has(source.id))) continue;
        const skipping = edges.find(edge => (edge.type === "success_condition" || edge.type === "success_no_match")
          && !reach([edge.target]).has(source.id) && reach([edge.target]).has(reader.id));
        if (!skipping) continue;
        const decision = task.activities.find(item => item.id === id)!, first = task.activities.find(item => item.id === skipping.target);
        add({ level: "check", area: "Mappings", title: "Mappings that read an activity which may not have run", where: place(task, reader),
          location: { kind: "inputMapping", taskId: task.id, activityId: reader.id },
          message: `${reader.name} reads ${source.name}, but ${source.name} does not run when ${decision.name} continues to ${first?.name || skipping.target}.`,
          remedy: `Map the value with a default, or set a task variable on every branch and read that instead.` });
        break;
      }
    }
  }

  function swallowedErrors(task: Task) {
    const ends = new Set(task.activities.filter(item => item.type === "end").map(item => item.id));
    const following = (id: string) => task.transitions.filter(edge => edge.source === id);
    for (const activity of task.activities) {
      const after = following(activity.id);
      // An End that maps the error returns it to the caller.
      const returned = after.some(edge => sourcesOf(task.activities.find(item => item.id === edge.target)?.config || {}).has(activity.name));
      if (activity.type === "catch" && !returned && after.every(edge => ends.has(edge.target)))
        add({ level: "check", area: "Failure handling", title: "Errors that disappear", where: place(task, activity), location: at(task, activity),
          message: `${activity.name} catches errors and does nothing with them, so a failed job looks successful.`, remedy: "Log the error, send it somewhere or rethrow it after the Catch." });
      for (const edge of after) if (edge.type === "error" && ends.has(edge.target))
        add({ level: "check", area: "Failure handling", title: "Errors that disappear", where: place(task, activity), location: { kind: "transition", taskId: task.id, id: edge.id },
          message: `The Error path of ${activity.name} goes straight to End, so a failed job looks successful.`, remedy: "Log the error or send it somewhere before the End." });
    }
  }

  function activityRules(task: Task) {
    const groups = new Map((task.groups || []).map(group => [group.id, group]));
    const loopOf = (id: string) => {
      const seen = new Set<string>();
      for (let group = task.groups?.find(item => item.member_activity_ids.includes(id)); group && !seen.has(group.id); group = groups.get(group.parent_group_id || "")) {
        if (group.type === "for_each" || group.type === "iterate") return group;
        seen.add(group.id);
      }
    };
    for (const activity of task.activities) {
      const { config, type } = activity, operation = String(config.operation || "");
      const own = { where: place(task, activity), location: at(task, activity) };
      for (const field of NAMED_PLACES.types.includes(type) ? NAMED_PLACES.fields : []) {
        const text = String(config[field] ?? "").trim();
        if (config.inputMappings?.[field] || /^\$\{[^}]+\}$/.test(text) || /^[\w:-]+\([\s\S]*\)$/.test(text)) continue;
        const value = [...text.matchAll(/\$\{([^}]*)\}/g)].map(match => match[1].trim()).find(name => !/^(properties|connections)\./.test(name));
        if (value) add({ ...own, level: "check", area: "Activities", title: "Values inside text in Configuration",
          message: `${activity.name} uses ${text} as it stands: \${${value}} is not replaced there.`, remedy: `Map ${field} on the Input tab, where text with values works.` });
      }
      const sql = type === "jdbc" || type === "snowflake" ? String(config.sql || config.statement || "") : "";
      if (sql) {
        const text = plainSql(sql), runtime = [...sql.matchAll(/\$\{([^}]*)\}/g)].map(match => match[1].trim()).filter(name => !/^(properties|connections)\./.test(name));
        if (runtime.length) add({ ...own, level: "check", area: "Security", title: "SQL built from message values",
          message: `${activity.name} puts ${listed(runtime.map(name => `\${${name}}`), 3)} into the SQL text, so a value can change the statement.`, remedy: "Use a parameter such as :id in the SQL and map the value to it." });
        if (type === "jdbc" && /^\s*(update|delete)\b/i.test(text) && !/\bwhere\b/i.test(text) && !text.includes("${")) add({ ...own, level: "check", area: "Activities", title: "SQL that changes every row",
          message: `${activity.name} runs ${/^\s*update/i.test(text) ? "UPDATE" : "DELETE"} without a WHERE.`, remedy: "Add a WHERE, unless every row must change." });
        if (/\bselect\s+(?:\w+\.)?\*/i.test(text)) add({ ...own, level: "tip", area: "Performance", title: "Queries that read every column",
          message: `${activity.name} uses SELECT *.`, remedy: "Name the columns you need. A new column in the table then cannot change the output." });
      }
      const web = type === "http" && operation !== "write_precondition" || type === "rest" && operation === "invoke" || type === "soap" && operation === "request_reply"
        || type === "basic" && ["graphql_invoke", "odata_query", "grpc_invoke"].includes(operation);
      const loop = ["jdbc", "snowflake"].includes(type) || web ? loopOf(activity.id) : undefined;
      if (loop) add({ ...own, level: "tip", area: "Performance", title: "Calls made once per loop item",
        message: `${activity.name} calls another system for every item of ${loop.name}.`,
        remedy: web ? "If the order does not matter, use Parallel For Each, or send several items in one request." : "Send the rows in one batch, or read them all in one query before the loop." });
      if ((type === "http" || type === "rest" && operation === "invoke") && /^(post|patch)$/i.test(String(config.method || "")) && !/idempotency-?key/i.test(JSON.stringify(config))) {
        const connection = project.resources.find(item => item.id === (bound(config.resourceId) ? activeValues[bound(config.resourceId)!] : config.resourceId));
        const repeat = config.retryNonIdempotent ?? connection?.config.retryNonIdempotent, name = bound(repeat);
        if (flag(name ? activeValues[name] : repeat)) add({ ...own, level: "check", area: "Failure handling", title: "Requests that can arrive twice",
          message: `${activity.name} repeats a ${String(config.method).toUpperCase()} without an Idempotency-Key.`, remedy: "Map a unique Idempotency-Key header, so the receiver can ignore a repeat." });
        else if (retrySettings(activity as any, activeValues).count) add({ ...own, level: "tip", area: "Failure handling", title: "Retries that do not apply",
          message: `${activity.name} has retries, but MINA only repeats a ${String(config.method).toUpperCase()} that was not sent yet.`, remedy: "Map a unique Idempotency-Key header if the receiver supports it. Every retry then applies." });
      }
      if (type === "basic" && operation === "mqtt_receive") {
        const value = (key: string) => { const name = bound(config[key]); return name ? activeValues[name] : config[key]; };
        const mode = String(value("acknowledgeMode") || "Auto").trim().toLowerCase(), clean = value("cleanSession");
        // The same rules as acknowledge_mode and receive in mqtt_connector.py; a mapped setting is only known at run time.
        const mapped = new Set(Object.keys((config.inputMappings || {}) as Record<string, unknown>));
        const missing = mode === "auto" || mode === "automatic" ? [] : [
          !mapped.has("qos") && String(value("qos") ?? 1).trim() === "0" && "Quality of service 1",
          !mapped.has("clientId") && !String(value("clientId") ?? "").trim() && "a Client ID",
          !mapped.has("cleanSession") && (clean == null || clean === "" || flag(clean)) && "Clean session off",
        ].filter((item): item is string => !!item);
        if (missing.length) add({ ...own, level: "fix", area: "Activities", title: "Messages that cannot be received again",
          message: `${activity.name} acknowledges later than on receipt, which needs ${listed(missing, 3)}.`, remedy: "Correct these settings, or choose Auto." });
        if (/^(client|manual)$/.test(mode) && !task.activities.some(item => item.type === "confirm" || item.type === "call_task")) add({ ...own, level: "check", area: "Activities", title: "Messages that are never confirmed",
          message: `${activity.name} waits for a Confirm Message, but none is used. The broker delivers the same messages again.`, remedy: "Add Confirm Message after the message is processed, or choose After job succeeds." });
      }
      if (type === "log") {
        const secrets = [...new Set(propertyReferences(config, declared).filter(key => environments.some(name => values.get(name)!.get(key)?.data_type === "password")))];
        if (secrets.length) add({ ...own, level: "fix", area: "Security", title: "Passwords written to the log",
          message: `${activity.name} logs ${listed(secrets)}.`, remedy: "Remove the password property from the message." });
      }
    }
    if (task.activities.length > LARGE_TASK) add({ level: "tip", area: "Maintenance", title: "Large tasks", where: place(task), location: at(task),
      message: `${task.name} has ${task.activities.length} activities.`, remedy: "Move a part with a clear purpose to a Subtask. It is easier to read, test and reuse." });
    if (starterMode(taskEntryActivities(task.activities, task.transitions)[0] || { type: "" }) === "http") for (const activity of taskEntryActivities(task.activities, task.transitions)) {
      const id = bound(activity.config.resourceId) ? activeValues[bound(activity.config.resourceId)!] : activity.config.resourceId;
      const setting = activity.config.authentication || project.resources.find(item => item.id === id)?.config.authentication;
      const mode = String((bound(setting) ? activeValues[bound(setting)!] : setting) || "None");
      if (mode.toLowerCase() === "none") add({ level: "tip", area: "Security", title: "Services anyone can call", where: place(task, activity), location: at(task, activity),
        message: `${activity.name} accepts requests without authentication.`, remedy: "Choose an authentication on its HTTP connection, unless an API gateway already checks the caller." });
    }
  }

  /** A message that is never confirmed comes back again and again, and a sender without an answer sends it again. */
  function starterRules(task: Task) {
    const steps: Activity[] = [], open = [task], seen = new Set([task.id]);
    while (open.length) for (const activity of open.pop()!.activities) {
      steps.push(activity);
      const called = activity.type === "call_task" ? callOf(project.tasks, activity).target as Task | undefined : undefined;
      if (called && !seen.has(called.id)) { seen.add(called.id); open.push(called); }
    }
    // A Subtask chosen while the task runs can hold the Confirm Message.
    const unknown = steps.some(item => item.type === "call_task" && String(item.config.dynamicTaskId || "").trim());
    for (const activity of taskEntryActivities(task.activities, task.transitions)) {
      const { config } = activity, own = { where: place(task, activity), location: at(task, activity) };
      const text = (key: string) => { const name = bound(config[key]); return String((name ? activeValues[name] : config[key]) ?? "").trim().toLowerCase(); };
      if (starterMode(activity) !== "listener") continue;
      const mode = text("acknowledgeMode");
      if (activity.type === "basic" && config.operation === "mllp_receive") {
        if (mode === "by the flow" && !unknown && !steps.some(item => item.config.operation === "mllp_reply")) add({ ...own, level: "fix", area: "Activities", title: "Messages that are never answered",
          message: `${activity.name} leaves the answer to the flow, but no MLLP Reply is used. The sender waits and then sends the message again.`, remedy: "Add an MLLP Reply on every path, or choose After job succeeds." });
        if (mode === "on receive") add({ ...own, level: "check", area: "Failure handling", title: "Messages a failed job loses",
          message: `${activity.name} answers before the message is processed, so the sender does not send it again when the job fails.`, remedy: "Choose After job succeeds, or store the message first." });
        // Only programs on the same computer reach a loopback address.
        const open = !/^(localhost|127(?:\.\d+){3}|::1)$/i.test(text("host").trim());
        if (open && !flag(text("tls"))) add({ ...own, level: "tip", area: "Security", title: "Data sent without encryption",
          message: `${activity.name} receives HL7 messages without TLS.`, remedy: "Turn on TLS, unless the network between both servers is protected." });
        if (open && !text("allowedClients") && !text("certificateAuthorityFile")) add({ ...own, level: "tip", area: "Security", title: "Services anyone can call",
          message: `${activity.name} accepts messages from every address.`, remedy: "Enter the addresses of the senders in Allowed senders, or require a client certificate." });
      } else if (["amqp", "ems", "jms", "kafka", "pubsub"].includes(activity.type) && /^(client|manual|explicit client)/.test(mode) && !flag(config.confirmOnSuccess) && !unknown
        && !steps.some(item => item.type === "confirm" || item.type === "amqp" && item.config.operation === "dead_letter")) add({ ...own, level: "check", area: "Activities", title: "Messages that are never confirmed",
          message: `${activity.name} waits for a Confirm Message, but none is used. The broker delivers the same messages again.`, remedy: "Add Confirm Message after the message is processed, or let MINA confirm it when the job succeeds." });
    }
  }

  function failures() {
    const listeners = new Set(tasks.filter(task => taskEntryActivities(task.activities, task.transitions).some(item => starterMode(item) === "listener")).map(task => task.id));
    for (const row of failureHandling(project as unknown as FailureProject)) {
      const own = { area: "Failure handling" as const, where: `${row.task} / ${row.activity}`, location: row.location };
      const retries = row.retries === "None" ? "It is not retried either." : `Retries: ${row.retries}.`;
      if (row.state === "unhandled") add({ ...own, title: "Calls with no path for a failure", level: listeners.has("id" in row.location ? String(row.location.id) : "") || row.retries !== "None" ? "tip" : "check",
        message: `If ${row.activity} fails: ${row.outcome.toLowerCase()}. ${retries}`, remedy: "Add an Error transition or a Catch that logs or stores the message. A message starter may rely on redelivery instead." });
      else if (row.state === "partial") add({ ...own, level: "tip", title: "Failures that are only partly handled", message: `${row.activity}: ${row.outcome}.`, remedy: "Add a Catch for all other errors, if they need the same care." });
      else if (row.state === "hidden") add({ ...own, level: "check", title: "Failures that are ignored", message: `${row.activity}: ${row.outcome}.`,
        remedy: "Check that later steps can do without its result, or use an Error transition." });
    }
  }

  function connectionRules() {
    const same = new Map<string, Connection[]>();
    for (const connection of connections) {
      const fields = rules.connectionFields(connection.type), location: SearchLocation = { kind: "resource", id: connection.id }, where = connectionPlace(connection);
      const literal = fields.filter(field => field.password && String(connection.config[field.key] ?? "").trim() && !String(connection.config[field.key]).includes("${"));
      if (literal.length) add({ level: "fix", area: "Security", title: "Passwords stored in the project", where, location,
        message: `${connection.name} has a fixed ${listed(literal.map(field => field.label))}.`, remedy: "Bind it to a property of type password, so it is encrypted and can differ per environment." });
      const unchecked = environments.filter(environment => {
        const config = Object.fromEntries(Object.entries(connection.config).map(([key, value]) => [key, bound(value) ? values.get(environment)!.get(bound(value)!)?.value : value]));
        const shown = (key: string) => fields.some(field => field.key === key && (!field.when || field.when(config)));
        return shown("verifyTls") && off(config.verifyTls) || shown("trustServerCertificate") && flag(config.trustServerCertificate) || shown("strictHostKeyChecking") && off(config.strictHostKeyChecking);
      });
      if (unchecked.length) add({ level: unchecked.some(isProduction) ? "check" : "tip", area: "Security", title: "Servers whose identity is not checked", where, location,
        message: `${connection.name} accepts any certificate or host key in ${unchecked.join(", ")}.`, remedy: "Turn verification on and add the server's certificate or host key." });
      if (Object.values(connection.config).some(value => String(value ?? "").trim())) {
        const key = JSON.stringify([connection.type, Object.entries(connection.config).filter(([, value]) => String(value ?? "") !== "").sort(([a], [b]) => a.localeCompare(b))]);
        same.set(key, [...same.get(key) || [], connection]);
      }
    }
    for (const [first, ...rest] of same.values()) if (rest.length) add({ level: "tip", area: "Maintenance", title: "Connections with the same settings", where: connectionPlace(first), location: { kind: "resource", id: first.id },
      message: `${first.name} and ${listed(rest.map(item => item.name))} have the same settings.`, remedy: "Keep one, so a change is made in one place." });
    const plain = new Map<string, string[]>();
    for (const environment of environments) for (const property of project.properties[environment]) {
      if (property.data_type === "string" && /(?:password|passwd|passphrase|secret|token|api[-_]?key)$/i.test(property.key) && String(property.value ?? "").trim() && !String(property.value).includes("${"))
        plain.set(property.key, [...plain.get(property.key) || [], environment]);
    }
    for (const [key, names] of plain) add({ level: "fix", area: "Security", title: "Passwords stored in the project", where: `${names[0]}.properties`, location: { kind: "property", key, environment: names[0] },
      message: `${key} looks like a secret but is plain text in ${names.join(", ")}.`, remedy: "Change its type to password, so it is encrypted." });
  }

  function addresses() {
    for (const row of externalSystems(project as unknown as SystemProject, environments)) {
      const own = { where: row.kind === "http" || row.location.kind === "resource" ? row.name : `${row.usedBy[0]?.name || ""} / ${row.name}`, location: row.location };
      const cells = Object.entries(row.cells), invalid = cells.filter(([, value]) => value.state === "invalid").map(([name]) => name);
      if (invalid.length) add({ ...own, level: "check", area: "Connections", title: "Addresses that cannot be read", message: `${row.setting} of ${row.name} is not a host name or URL in ${invalid.join(", ")}.`, remedy: "Correct the address." });
      // A sample or library server on this computer is not a firewall risk.
      const open = cells.filter(([, value]) => /url|endpoint/i.test(row.setting) && value.addresses.some(item => item.scheme === "http" && !/^(localhost|127\.|::1|0\.0\.0\.0)/.test(item.host))).map(([name]) => name);
      if (open.length) add({ ...own, level: open.some(isProduction) ? "check" : "tip", area: "Security", title: "Data sent without encryption",
        message: `${row.name} uses http:// in ${open.join(", ")}.`, remedy: "Use https://, unless the network between both servers is protected." });
      if (row.warning) add({ ...own, level: "check", area: "Environments", title: "Production addresses to check", message: `${row.name}: ${row.warning}.`, remedy: "Bind the address to a property and give production its own value." });
    }
  }

  function maintenance() {
    const unused = unusedItems(project as unknown as SearchProject);
    for (const row of unused) if (row.kind !== "Property") add({ level: "tip", area: "Maintenance", title: "Unused items", where: row.detail, location: row.location,
      message: `${row.kind === "Task" ? "Subtask" : row.kind} ${row.name} is not used.`, remedy: "Remove it, or keep it if another application needs it." });
    propertyReview(project, rules, unused.filter(row => row.kind === "Property").map(row => row.name)).forEach(add);
    const circles = new Map(callMap(project.tasks).rows.filter(row => row.note === "recursion" && row.caller).map(row => [`${row.caller!.taskId}/${row.caller!.activityId}`, row]));
    for (const { caller, task: called } of circles.values()) {
      const task = tasks.find(item => item.id === caller!.taskId);
      // Validate Project reports the same call in its own words.
      const known = findings.some(item => item.title === loopedCalls && item.issue?.activityId === caller!.activityId && item.issue?.taskId === caller!.taskId);
      if (task && !known) add({ level: "check", area: "Task flow", title: loopedCalls, where: `${place(task)} / ${caller!.name}`, location: { kind: "task", id: task.id, activityId: caller!.activityId },
        message: `${caller!.name} calls ${called?.name || task.name} again.`, remedy: "Make sure a condition ends the circle, or use a loop." });
    }
  }

  /** project:/Files/a.txt is a file of the project; Run, Debug and the deployed application stop when it is gone. */
  function missingFiles() {
    const files = new Set((project.files || []).map(file => `project:/${file.folder}/${file.name}`.toLowerCase()));
    const lost = (value: unknown): string[] => typeof value === "string" ? value.startsWith("project:/") && !value.startsWith("project:/Libraries/") && !value.includes("${") && !files.has(value.trim().toLowerCase()) ? [value.trim()] : []
      : value && typeof value === "object" ? Object.values(value).flatMap(lost) : [];
    const report = (paths: string[], where: string, location: SearchLocation) => paths.length && add({ level: "fix", area: "Project", title: "Project files that do not exist", where, location,
      message: `${listed([...new Set(paths)])} is not under Resources in Project Explorer.`, remedy: "Add the file, or choose another path." });
    for (const task of tasks) for (const activity of task.activities) report(lost(activity.config), place(task, activity), at(task, activity));
    for (const item of project.resources) if (!item.library_origin) report(lost(item.config), item.name, { kind: "resource", id: item.id });
    for (const [environment, items] of Object.entries(project.properties)) for (const item of items)
      report(lost(item.value), `${environment}.properties / ${item.key}`, { kind: "property", environment, key: item.key });
  }

  /** A saved suite with a step that no longer exists stops at its first problem, so nothing is tested. */
  function brokenTests() {
    const steps = new Map(project.tasks.map(task => [task.id, new Set(task.activities.map(item => item.id))]));
    for (const [suite, content] of Object.entries(project.test_suites || {})) for (const [index, item] of (Array.isArray(content?.cases) ? content.cases as Config[] : []).entries()) {
      const task = tasks.find(entry => entry.id === item?.task);
      const rows = ["mocks", "assertions", "verify", "verifyOrder"].flatMap(key => Array.isArray(item?.[key]) ? item[key] as Config[] : []);
      const lost = rows.filter(row => row?.task !== undefined && row?.activity !== undefined && !steps.get(String(row.task))?.has(String(row.activity)));
      if (task && !lost.length) continue;
      add({ level: "check", area: "Tests", title: "Tests that no longer match the application", where: `${suite} / ${item?.name || `Case ${index + 1}`}`, location: task ? at(task) : undefined,
        message: task ? `${plural(lost.length, "mock or check", "mocks or checks")} of this test ${lost.length === 1 ? "uses" : "use"} an activity that was removed.` : "The task of this test does not exist.",
        remedy: "Correct or remove the case under Run → MYPYUnit. The whole suite does not start before that." });
    }
  }

  function tests() {
    missingFiles();
    brokenTests();
    const cases = Object.values(project.test_suites || {}).flatMap(suite => Array.isArray(suite?.cases) ? suite.cases : []).map(item => String(item?.task ?? ""));
    const untested = tasks.filter(task => !cases.includes(task.id) && !cases.includes(task.name));
    if (!tasks.length || !untested.length) return;
    add({ level: "tip", area: "Tests", title: "Tasks without a test", where: cases.length ? listed(untested.map(task => task.name)) : project.name, location: at(untested[0]),
      message: cases.length ? `${untested.length} of ${tasks.length} tasks have no MYPYUnit test.` : "The project has no MYPYUnit tests.",
      remedy: "Add a test case under Run → MYPYUnit, first for the tasks that change data." });
  }
}

/** Names of the activities a setting or mapping reads, without values that already have a fallback. */
function sourcesOf(config: Config): Set<string> {
  const names = new Set<string>();
  const visit = (value: unknown) => {
    if (typeof value === "string") {
      if (value.startsWith(CONSTANT) || /\b(?:coalesce|default|exists|if|is-?empty|not)\w*\s*\(/i.test(value)) return;
      for (const match of value.matchAll(/\$\{(?:activities\.)?([^.}[]+)/g)) names.add(match[1].trim());
    } else if (value && typeof value === "object") Object.values(value).forEach(visit);
  };
  for (const [key, value] of Object.entries(config)) if (key !== "errorPolicy" && key !== "sampleInput") visit(value);
  return names;
}

export function reviewGroups(findings: ReviewFinding[]): ReviewGroup[] {
  const groups = new Map<string, ReviewGroup>();
  for (const finding of findings) {
    const { level, area, title } = finding, key = JSON.stringify([level, area, title]);
    const group = groups.get(key) || { key, level, area, title, findings: [] };
    group.findings.push(finding);
    groups.set(key, group);
  }
  return [...groups.values()];
}

export const reviewSize = ({ tasks, activities, connections }: Review) => `${plural(tasks, "task")} · ${plural(activities, "activity", "activities")} · ${plural(connections, "connection")}`;

/** What the review means, in one sentence. */
export function reviewVerdict(findings: ReviewFinding[]): string {
  const count = (level: ReviewLevel) => findings.filter(item => item.level === level).length;
  if (count("fix")) return `Not ready: ${plural(count("fix"), "problem")} must be fixed first.`;
  if (count("check")) return `Nothing blocks this application, but ${plural(count("check"), "point needs", "points need")} a check before go-live.`;
  return findings.length ? "No problems found, only suggestions." : "No problems found.";
}
