// Rename an activity and everything in the project that names it. Pure: the
// caller shows `changes` and `review` first, then keeps `project`.
import type { DeleteReference } from "./deleteReferences";
import type { RefactorProject, RefactorTask } from "./studioRefactor";
import type { SearchLocation } from "./projectSearch";
import { fillProperties } from "./propertyNames";
import { activityReferenceName, reservedReferenceNames, resolveWorkspaceSubtask } from "./studioObjectName";
import { remapSuiteActivities, type ProjectTestSuites } from "./mypyUnitProjectSuites";
import { renameTransitionReference } from "./TransitionConditionEditor";

type Edge = RefactorTask["transitions"][number] & { bw_xpath?: { variables?: Record<string, string>; [key: string]: unknown } };
export type ActivityRenamePlan<P> = { project: P; changes: DeleteReference[]; review: DeleteReference[] };

const CONSTANT = "__mina_constant__:";
// Documents and samples: nothing in them is resolved when the project runs.
const DATA = new Set(["constant", "openApiDocument", "openApiReferenceDocuments", "templateHistory", "testCases", "contractBaseline", "sourceSchema",
  "targetSchema", "targetSchemaText", "sourceSchemaText", "schemaText", "interfaceSchemaText", "sampleData", "samplePayload"]);
const PROGRAM = /script|code|stylesheet|xpath|xquery|expression|xmlSource/i;
// Settings outside mappings that are evaluated as an expression without ${...}.
const EVALUATED = /(^|\.)(inputMappings|mappings|condition|stopCondition|source|select|groupBy|sortBy|value$)/;
const PARTS = /\$\{[^{}]*\}|\[\s*(['"])[^'"\]]*\1\s*\]|"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'/g;
const escape = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Every evaluated string is passed to `rewrite`; unchanged branches keep their identity. */
function walk(value: unknown, rewrite: (text: string, path: string) => string, path = ""): unknown {
  if (typeof value === "string") return value.startsWith(CONSTANT) ? value : rewrite(value, path);
  if (Array.isArray(value)) {
    const next = value.map((item, index) => walk(item, rewrite, `${path}[${index + 1}]`));
    return next.some((item, index) => item !== value[index]) ? next : value;
  }
  if (!value || typeof value !== "object") return value;
  let changed = false;
  const next = Object.fromEntries(Object.entries(value).map(([key, item]) => {
    const child = DATA.has(key) ? item : walk(item, rewrite, path ? `${path}.${key}` : key);
    if (child !== item) changed = true;
    return [key, child];
  }));
  return changed ? next : value;
}

export function planActivityRename<P extends RefactorProject>(project: P, taskId: string, id: string, requested: string): ActivityRenamePlan<P> | null {
  const owner = project.tasks.find(task => task.id === taskId && !task.library_origin);
  const activity = owner?.activities.find(item => item.id === id);
  if (!owner || !activity) return null;
  const from = activityReferenceName(activity.name), to = activityReferenceName(requested);
  if (reservedReferenceNames.has(to)) return null;
  const old = [...new Set([id, from])].filter(name => name !== to);
  if (!old.length) return { project, changes: [], review: [] };
  const names = [...old].sort((a, b) => b.length - a.length).map(escape).join("|"), task = escape(taskId);
  // ${input.id} is the job input, also when an imported project has an activity of that name. Only the long form names the activity.
  const short = [...old].filter(name => !reservedReferenceNames.has(name)).sort((a, b) => b.length - a.length).map(escape).join("|") || "(?!)";
  // ${Name.field}, activities.Name.output, activities["Name"]
  const own: [RegExp, string][] = [
    [new RegExp(`(\\$\\{\\s*)(?:${short})(?=\\s*[.}[])`, "g"), `$01${to}`],
    [new RegExp(`(?<!tasks(?:\\.[^.\\s}]+|\\[[^\\]]*\\])\\.)(?<!/)(\\bactivities\\.)(?:${names})(?![\\w-])`, "g"), `$01${to}`],
    [new RegExp(`(?<!tasks(?:\\.[^.\\s}]+|\\[[^\\]]*\\])\\.?\\[?\\s*['"]?)(\\bactivities(?:['"]\\s*\\])?\\??\\.?\\[\\s*(['"]))(?:${names})(\\2\\s*\\])`, "g"), `$01${to}$03`],
  ];
  // tasks.<task>.activities.Name, from any task that runs after this one
  const scope = `\\btasks(?:\\.${task}|\\[\\s*['"]${task}['"]\\s*\\])(?:\\.activities|\\[\\s*['"]activities['"]\\s*\\])`;
  const across: [RegExp, string][] = [
    [new RegExp(`(${scope}\\.)(?:${names})(?![\\w-])`, "g"), `$01${to}`],
    [new RegExp(`(${scope}\\[\\s*(['"]))(?:${names})(\\2\\s*\\])`, "g"), `$01${to}$03`],
  ];
  const apply = (rules: [RegExp, string][], text: string) => rules.reduce((result, [pattern, next]) => result.replace(pattern, next), text);
  const bareSource = new RegExp(`^(\\s*)(?:${short})(?=[.[]|\\s*$)`);
  // Text in quotes is a value. Only ${...} is a reference there, and not even that in a condition.
  const rewrite = (rules: [RegExp, string][], text: string, path: string): string => {
    if (PROGRAM.test(path)) return apply(rules, text);
    const held: string[] = [], hold = (part: string) => `\u0001${held.push(part) - 1}\u0001`;
    const condition = /(^|\.)\w*condition$/i.test(path);
    let next = text.replace(PARTS, part => part[0] === "$" ? hold(apply(rules, part)) : part[0] === "[" ? part
      : hold(condition ? part : part.replace(/\$\{[^{}]*\}/g, token => apply(rules, token))));
    if (EVALUATED.test(path)) next = apply(rules, next);
    // A DataCompose source can be a plain path: Parse-Order.id
    if (rules !== across && /^mappings\b.*\.(source|select)$/.test(path)) next = next.replace(bareSource, `$01${to}`);
    return next.replace(/\u0001(\d+)\u0001/g, (_match, index) => held[+index]);
  };
  // Mentions whose meaning cannot be proven: an XPath variable, a quoted name in a program, or a setting that holds only the name.
  const variable = new RegExp(`\\$(?:${names})(?![\\w-])`), quoted = new RegExp(`(['"])(?:${names})\\1`);
  const unsure = (text: string, path: string) => variable.test(text) || (PROGRAM.test(path) && quoted.test(text)) ||
    (/activit|step/i.test(path.slice(path.lastIndexOf(".") + 1)) && old.includes(text.trim()));

  const changes: DeleteReference[] = [], review: DeleteReference[] = [];
  const unique = <T,>(items: T[]) => [...new Set(items)];
  const visit = <T,>(value: T, rules: [RegExp, string][], name: string, kind: string, where: string, location: SearchLocation | undefined, check: boolean, doubt = false): T => {
    const changed: string[] = [], doubtful: string[] = [];
    const next = walk(value, (text, path) => {
      const result = rewrite(rules, text, path);
      if (doubt && rewrite(own, text, path) !== text) doubtful.push(path || "value");
      if (result !== text) changed.push(path || "value");
      if (check && unsure(result, path)) doubtful.push(path || "value");
      return result;
    }) as T;
    const row = (fields: string[]) => ({ key: JSON.stringify([kind, where, name, location]), name, kind, detail: [where, ...unique(fields)].join(" · "), location });
    if (changed.length) changes.push(row(changed));
    if (doubtful.length) review.push(row(doubtful));
    return next;
  };
  const place = (item: RefactorTask) => `${item.package_path || "Default"}/${item.name}`;
  // Outputs travel with a call: the caller keeps those of the task it called, and the called task reads the caller's.
  const targets = (item: RefactorTask) => item.activities.filter(entry => entry.type === "call_task").flatMap(entry => [entry.config?.taskId, entry.config?.dynamicTaskId])
    .flatMap(value => {
      const text = String(value || "").trim();
      return text.includes("${") ? Object.values(project.properties || {}).map(list => String(fillProperties(text, new Map(list.map(entry => [entry.key, entry.value]))) ?? "")) : [text];
    }).map(value => resolveWorkspaceSubtask(project.tasks as (RefactorTask & { kind: string })[], value)?.id).filter(Boolean) as string[];
  const graph = new Map(project.tasks.map(item => [item.id, targets(item)]));
  const reached = new Set([taskId]);
  for (const step of reached) for (const [caller, called] of graph) if (called.includes(step)) reached.add(caller);
  for (const step of reached) for (const called of graph.get(step) || []) reached.add(called);
  // Another activity with this name, in any task, makes the short form ambiguous there.
  const holds = (item: RefactorTask) => item.activities.some(entry => old.includes(entry.id));
  const related = (item: RefactorTask) => item.id !== taskId && !holds(item) && reached.has(item.id);
  const alone = project.tasks.filter(holds).length === 1;
  const calls = (item: RefactorTask) => alone && related(item), doubted = (item: RefactorTask) => !alone && related(item);

  const tasks = project.tasks.map(item => {
    if (item.library_origin) return item;
    const mine = item.id === taskId, rules = mine || calls(item) ? [...own, ...across] : across, where = place(item);
    const labels = new Map(item.activities.map(entry => [entry.id, entry.name]));
    const activities = item.activities.map(entry => {
      const config = visit(entry.config, rules, entry.name, "Activity", where, { kind: "task", id: item.id, activityId: entry.id }, mine, doubted(item));
      return mine && entry.id === id ? { ...entry, id: to, name: to, config } : config === entry.config ? entry : { ...entry, config };
    });
    const groups = item.groups?.map(group => {
      const config = visit(group.config, rules, group.name, "Loop", where, group.id ? { kind: "group", taskId: item.id, id: group.id } : { kind: "task", id: item.id }, mine, doubted(item));
      const members = mine && Array.isArray(group.member_activity_ids) && group.member_activity_ids.includes(id)
        ? group.member_activity_ids.map((member: string) => member === id ? to : member) : group.member_activity_ids;
      return config === group.config && members === group.member_activity_ids ? group : { ...group, config, member_activity_ids: members };
    });
    const transitions = (item.transitions as Edge[]).map(edge => {
      const label = `${labels.get(edge.source) || edge.source} → ${labels.get(edge.target || "") || edge.target || ""}`;
      const location: SearchLocation = { kind: "transition", taskId: item.id, id: edge.id };
      const row: DeleteReference = { key: JSON.stringify([item.id, edge.id]), name: label, kind: "Transition condition", detail: where, location };
      let condition = edge.condition;
      if (typeof condition === "string") {
        // Text in quotes is a value in a condition, so it is compared and never rewritten.
        if (mine || calls(item)) condition = renameTransitionReference(condition as string, id, from, to);
        condition = (condition as string).replace(/"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'|\$\{[^{}]+\}/g, token => token[0] === "$" ? apply(rules, token) : token);
        if (mine && variable.test(condition as string) || doubted(item) && renameTransitionReference(condition as string, id, from, to) !== condition) review.push(row);
      }
      const variables = edge.bw_xpath?.variables;
      const bound = variables && walk(variables, text => mine ? text.replace(new RegExp(`^(activities\\.)(?:${names})(?=\\.output(?:\\.|$))`), (_match, prefix: string) => prefix + to) : text) as Record<string, string>;
      if (condition !== edge.condition || bound !== variables) changes.push(row);
      const source = mine && edge.source === id ? to : edge.source, target = mine && edge.target === id ? to : edge.target;
      return condition === edge.condition && bound === variables && source === edge.source && target === edge.target ? edge
        : { ...edge, condition, source, target, ...(bound === variables ? {} : { bw_xpath: { ...edge.bw_xpath, variables: bound } }) };
    });
    const tracked = item.tracked_fields && visit(item.tracked_fields, rules, "Tracked fields", "Tracked fields", where, { kind: "task", id: item.id }, false, doubted(item));
    if (!mine && tracked === item.tracked_fields && activities.every((entry, index) => entry === item.activities[index]) &&
      transitions.every((edge, index) => edge === item.transitions[index]) && (!groups || groups.every((group, index) => group === item.groups![index]))) return item;
    return { ...item, activities, transitions, ...(groups ? { groups } : {}), ...(tracked ? { tracked_fields: tracked } : {}) };
  });

  // A custom function reads the activities of whichever task uses it.
  const functions = project.custom_functions?.map(item => {
    const expression = visit(item.expression, alone ? [...own, ...across] : across, item.name, "Custom function", "Custom functions", undefined, false, !alone);
    return expression === item.expression ? item : { ...item, expression };
  });

  const suites = project.test_suites as ProjectTestSuites | undefined;
  const renamed = remapSuiteActivities(suites, new Map([[taskId, new Map(old.map(name => [name, to]))]]));
  for (const name of Object.keys(suites || {})) if (JSON.stringify(suites![name]) !== JSON.stringify(renamed![name]))
    changes.push({ key: JSON.stringify(["suite", name]), name, kind: "Test suite", detail: "mypyUnit mocks and checks" });
  return { project: { ...project, tasks, process: undefined, ...(functions ? { custom_functions: functions } : {}), ...(suites ? { test_suites: renamed } : {}) }, changes, review };
}
