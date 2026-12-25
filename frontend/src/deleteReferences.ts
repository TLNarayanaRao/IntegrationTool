// What still refers to something the user is about to delete. Pure functions
// over a project snapshot; the delete pop-up lists the rows they return.
import { projectReferences, type ReferenceTarget, type SearchLocation, type SearchProject } from "./projectSearch";
import { variableUsages, type RefactorLocation, type RefactorProject, type VariableTarget } from "./studioRefactor";
import { pruneGroupMembers } from "./groupEditing";
import { planActivityRename } from "./activityRename";

export type DeleteReference = { key: string; name: string; kind: string; detail: string; location?: RefactorLocation };
type Row = DeleteReference & { location: SearchLocation };
type Group = { id: string; name: string; type?: string; member_activity_ids: string[]; parent_group_id?: string | null; config: Record<string, unknown> };
type SuiteProject = SearchProject & { test_suites?: Record<string, unknown> };

const ownTask = (project: SearchProject, taskId: string) => project.tasks.find(item => item.id === taskId && !item.library_origin);
const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

/** The mypyUnit suites that mock or check one of these activities. */
function suiteReferences(project: SuiteProject, taskId: string, names: Map<string, string>, whole = false): DeleteReference[] {
  return Object.entries(project.test_suites || {}).flatMap(([suite, document]) => {
    const used = new Set<string>();
    const visit = (value: unknown): void => {
      if (Array.isArray(value)) { value.forEach(visit); return; }
      if (!value || typeof value !== "object") return;
      const row = value as Record<string, unknown>;
      if (row.task === taskId) {
        if (typeof row.activity === "string" && names.has(row.activity)) used.add(names.get(row.activity)!);
        else if (whole) used.add("the task");
      }
      Object.values(row).forEach(visit);
    };
    visit(document);
    return used.size ? [{ key: JSON.stringify(["suite", suite]), name: suite, kind: "Test suite", detail: `mypyUnit · tests ${[...used].join(", ")}` }] : [];
  });
}

/** Activities that stay and read the output of an activity that is deleted. */
export function activityDeleteReferences(project: SuiteProject, taskId: string, ids: readonly string[]): DeleteReference[] {
  const task = ownTask(project, taskId);
  if (!task) return [];
  const removed = new Set(ids), names = new Map(task.activities.map(item => [item.id, item.name]));
  // A loop left without activities is deleted with them, and so is a transition at either end.
  const loops = new Set(pruneGroupMembers((task.groups || []) as unknown as Group[], removed).map(group => group.id));
  const goneTransitions = new Set((task.transitions || []).filter(edge => removed.has(edge.source) || removed.has(edge.target || "")).map(edge => edge.id));
  const stays = (location: SearchLocation) => "taskId" in location && location.taskId !== taskId || location.kind === "task" && location.id !== taskId ? true
    : location.kind === "inputMapping" ? !removed.has(location.activityId)
    : location.kind === "transition" ? !goneTransitions.has(location.id)
    : location.kind === "group" ? loops.has(location.id)
    : !(location.kind === "task" && location.activityId && removed.has(location.activityId));
  const rows = ids.flatMap(id => (projectReferences(project, { kind: "activity", taskId, id }) as Row[]).filter(row => stays(row.location))
    .map((row): DeleteReference => ({ ...row, key: `${id}:${row.key}`, detail: ids.length > 1 ? `${row.detail} · uses ${names.get(id)}` : row.detail })));
  // What a rename would touch also covers other tasks, tracked fields, imported conditions and custom functions.
  const place = (location: DeleteReference["location"]) => !location ? "" : location.kind === "inputMapping" ? JSON.stringify([location.taskId, location.activityId])
    : location.kind === "task" ? JSON.stringify([location.id, location.activityId]) : JSON.stringify([location.kind, "id" in location && location.id, "taskId" in location && location.taskId]);
  for (const id of ids) {
    const listed = new Set(rows.filter(row => row.key.startsWith(`${id}:`)).map(row => place(row.location)));
    const plan = planActivityRename(project as unknown as RefactorProject, taskId, id, `Deleted-${id}`);
    for (const row of plan ? [...plan.changes, ...plan.review] : []) {
      if (row.kind === "Test suite" || listed.has(place(row.location)) && row.location || row.location && !stays(row.location as SearchLocation)) continue;
      listed.add(place(row.location));
      rows.push({ ...row, key: `${id}:${row.kind}:${row.key}`, detail: ids.length > 1 ? `${row.detail} · uses ${names.get(id)}` : row.detail });
    }
  }
  // ${last…} means whatever ran before, so only the direct followers are affected.
  for (const edge of task.transitions || []) {
    if (!removed.has(edge.source) || !edge.target || removed.has(edge.target)) continue;
    const next = task.activities.find(item => item.id === edge.target);
    if (next && /\$\{last[.}[]/.test(JSON.stringify(next.config))) rows.push({ key: JSON.stringify(["last", edge.id]), name: next.name, kind: "Previous output",
      detail: `Reads \${last…}, now the output of ${names.get(edge.source)}`, location: { kind: "task", id: taskId, activityId: next.id } });
  }
  return [...rows, ...suiteReferences(project, taskId, new Map(ids.map(id => [id, names.get(id) || id])))];
}

/** Activities that would no longer run, or lose the data they map, without this transition. */
export function transitionDeleteReferences(project: SearchProject, taskId: string, transitionId: string): DeleteReference[] {
  const task = ownTask(project, taskId), all = task?.transitions || [], edge = all.find(item => item.id === transitionId);
  if (!task || !edge?.target) return [];
  const reach = (edges: typeof all, start: string, forward: boolean) => {
    const seen = new Set<string>(), pending = [start];
    for (const id of pending) for (const item of edges) {
      const from = forward ? item.source : item.target, to = forward ? item.target : item.source;
      if (from === id && to && !seen.has(to)) { seen.add(to); pending.push(to); }
    }
    return seen;
  };
  const left = all.filter(item => item.id !== transitionId), names = new Map(task.activities.map(item => [item.id, item.name]));
  const rows: DeleteReference[] = [];
  if (!left.some(item => item.target === edge.target)) rows.push({ key: "unreached", name: names.get(edge.target) || edge.target, kind: "Not reached",
    detail: "No other transition leads to this activity, so it will not run", location: { kind: "task", id: taskId, activityId: edge.target } });
  const after = [edge.target, ...reach(all, edge.target, true)];
  const lost = new Map(after.map(id => {
    const now = reach(left, id, false);
    return [id, new Set([...reach(all, id, false)].filter(source => !now.has(source)))] as const;
  }));
  for (const source of new Set([...lost.values()].flatMap(ids => [...ids]))) {
    for (const row of projectReferences(project, { kind: "activity", taskId, id: source }) as Row[]) {
      const reader = row.location.kind === "inputMapping" ? row.location.activityId : row.location.kind === "task" ? row.location.activityId : undefined;
      if (reader && lost.get(reader)?.has(source)) rows.push({ ...row, key: `${source}:${row.key}`, detail: `${row.detail} · uses ${names.get(source)}` });
    }
  }
  return rows;
}

/** The names a loop declares for the activities inside it. */
export function loopVariableNames(group: Group): string[] {
  const config = group.config || {}, type = String(group.type || ""), text = (value: unknown) => typeof value === "string" ? value.trim() : "";
  const collection = ["iterate", "for_each", "parallel_for_each"].includes(type);
  return [...new Set([
    ...(collection || ["while", "repeat", "repeat_on_error"].includes(type) ? [text(config.indexVariable) || "index", "currentIndex"] : []),
    ...(collection ? [text(config.currentElementName) || text(config.itemVariable) || "currentElement", "currentElement"] : []),
    ...(config.accumulateOutput ? [text(config.accumulatorVariable) || `${group.id}Results`] : []),
    ...(Array.isArray(config.localVariables) ? config.localVariables.map(item => text(item?.name)).filter(Boolean) : []),
  ])];
}

/** The task's activities, loops and transitions that use a variable of this loop. */
export function loopDeleteReferences(project: SearchProject, taskId: string, groupId: string): DeleteReference[] {
  const task = ownTask(project, taskId), groups = (task?.groups || []) as unknown as Group[], group = groups.find(item => item.id === groupId);
  if (!task || !group) return [];
  // An enclosing loop or the task can declare the same name; it then keeps its meaning.
  const outer = new Set((task.task_variables || []).map(item => item.name));
  for (let parent = groups.find(item => item.id === group.parent_group_id), guard = 0; parent && guard < groups.length; guard++) {
    loopVariableNames(parent).forEach(name => outer.add(name));
    const next: string | null | undefined = parent.parent_group_id;
    parent = groups.find(item => item.id === next);
  }
  // From the innermost loop around something outwards. A loop's own settings are read outside it.
  const depth = (item: Group): number => { const next = groups.find(other => other.id === item.parent_group_id); return next && next !== item ? 1 + depth(next) : 0; };
  const around = (inner?: Group) => {
    const chain: Group[] = [];
    for (let item = inner; item && !chain.includes(item); item = groups.find(other => other.id === item!.parent_group_id)) chain.push(item);
    return chain;
  };
  const loopsOf = (activityId?: string) => around(groups.filter(item => activityId && item.member_activity_ids.includes(activityId)).sort((a, b) => depth(b) - depth(a))[0]);
  const ownedElsewhere = (location: RefactorLocation, name: string) => {
    const edge = location.kind === "transition" ? (task.transitions || []).find(item => item.id === location.id) : undefined;
    const holder = location.kind === "group" ? groups.find(item => item.id === location.id) : undefined;
    const chain = holder ? around(new RegExp(`vars\\.${name}(?![\\w-])`).test(JSON.stringify(holder.config?.source ?? "")) ? groups.find(item => item.id === holder.parent_group_id) : holder)
      : loopsOf(location.kind === "inputMapping" || location.kind === "task" ? location.activityId : edge?.source);
    const declares = chain.find(item => loopVariableNames(item).includes(name));
    return !!declares && declares.id !== groupId;
  };
  const rows = new Map<string, DeleteReference>();
  for (const name of loopVariableNames(group).filter(item => !outer.has(item))) {
    for (const row of variableUsages(project as unknown as RefactorProject, { kind: "variable", taskId, id: name })) {
      if (row.location.kind === "group" && row.location.id === groupId || ownedElsewhere(row.location, name)) continue;
      const known = rows.get(row.key);
      if (known) known.detail += `, ${name}`;
      else rows.set(row.key, { key: row.key, name: row.name, kind: row.kind, detail: `${row.detail} · uses ${name}`, location: row.location });
    }
  }
  // current(), position() and the like read the item of the innermost loop.
  const repeats = (item: Group) => ["iterate", "for_each", "parallel_for_each", "while", "repeat", "repeat_on_error"].includes(String(item.type));
  for (const activity of repeats(group) ? task.activities : []) {
    if (loopsOf(activity.id).find(repeats)?.id !== groupId) continue;
    const field = currentItemField(activity.config);
    const location: RefactorLocation = { kind: "task", id: taskId, activityId: activity.id };
    if (field) rows.set(`current:${activity.id}`, { key: `current:${activity.id}`, name: activity.name, kind: "Activity", detail: `${field} · reads the loop's current item`, location });
  }
  return [...rows.values()];
}

/** The first setting that reads the loop's current item, outside a mapping that repeats by itself. */
function currentItemField(config: Record<string, unknown>): string | undefined {
  const focus = /(?<![\w-])(?:current|current-element|current-group|position|parent-item)\(\)/;
  const reads = (value: unknown): boolean => typeof value === "string" ? !value.startsWith("__mina_constant__:") && focus.test(value.replace(/"[^"]*"|'[^']*'/g, ""))
    : !!value && typeof value === "object" && Object.values(value).some(reads);
  const inputs = Object.entries((config.inputMappings || {}) as Record<string, any>).filter(([target]) => target !== "$occurrences");
  const repeated = inputs.filter(([, rule]) => ["for-each", "for-each-group"].includes(rule?.$rule)).map(([target]) => `${target.replace(/\.+$/, "")}.`);
  const input = inputs.find(([target, rule]) => !repeated.some(parent => target.startsWith(parent)) &&
    reads(["for-each", "for-each-group"].includes(rule?.$rule) ? [rule.source, rule.select] : rule));
  return input?.[0] ?? Object.entries(config).find(([key, value]) => key !== "inputMappings" && key !== "mappings" && typeof value === "string" && focus.test(value) && /^[\w-]+\(\)/.test(value.trim()))?.[0];
}

/** Lookup table values that exist only for this environment. */
export function environmentDeleteReferences(project: SearchProject, environment: string): DeleteReference[] {
  return Object.entries(project.lookup_tables || {}).filter(([, layers]) => Object.keys(layers[environment] || {}).length).map(([name, layers]) => ({
    key: JSON.stringify(["lookup", name]), name, kind: "Lookup Table",
    detail: `${plural(Object.keys(layers[environment]).length, "value")} for ${environment} that no other environment uses`, location: { kind: "lookup", name },
  }));
}

/** References to a task, connection, schema, property, table or variable that stay after it is deleted. */
export function objectDeleteReferences(project: SuiteProject, target: ReferenceTarget | VariableTarget): DeleteReference[] {
  if (target.kind === "variable") return variableUsages(project as unknown as RefactorProject, target);
  if (target.kind === "activity") return activityDeleteReferences(project, target.taskId, [target.id]);
  const rows = (projectReferences(project, target) as Row[]).filter(row => target.kind !== "task" ||
    !(row.location.kind === "task" && row.location.id === target.id));
  if (target.kind !== "task") return rows;
  const names = new Map((ownTask(project, target.id)?.activities || []).map(item => [item.id, item.name]));
  return [...rows, ...suiteReferences(project, target.id, names, true)];
}
