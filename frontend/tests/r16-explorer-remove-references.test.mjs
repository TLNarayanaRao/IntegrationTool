// What the delete and rename pop-ups list, and what a rename updates.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test, { after } from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom", logLevel: "error" });
after(() => vite.close());
const { activityDeleteReferences, transitionDeleteReferences, loopDeleteReferences, environmentDeleteReferences, objectDeleteReferences } = await vite.ssrLoadModule("/src/deleteReferences.ts");
const { planActivityRename } = await vite.ssrLoadModule("/src/activityRename.ts");
const read = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");
const names = rows => rows.map(row => row.name);

const project = {
  active_environment: "local",
  tasks: [
    { id: "main", name: "Orders", kind: "starter", activities: [
      { id: "publish", name: "Publish", type: "kafka", config: { resourceId: "bus" } },
      { id: "call", name: "Dispatch", type: "call_task", config: { taskId: "validate" } },
      { id: "parse", name: "Parse", type: "flat", config: { dataFormatId: "format" } },
    ], transitions: [] },
    { id: "validate", name: "Validate", kind: "subtask", activities: [{ id: "self", name: "Loop", type: "call_task", config: { taskId: "validate" } }], transitions: [] },
    { id: "unused", name: "Unused", kind: "subtask", activities: [], transitions: [] },
  ],
  resources: [{ id: "bus", name: "Broker", type: "kafka", config: {} }, { id: "idle", name: "Idle", type: "jdbc", config: {} }],
  schemas: [{ id: "format", name: "Rows.json", content: "{}" }, { id: "types", name: "Types.xsd", content: "<xs:schema/>" },
    { id: "order", name: "Order.xsd", content: '<xs:schema><xs:include schemaLocation="../shared/Types.xsd"/></xs:schema>' }],
  properties: { local: [], qa: [] },
  lookup_tables: { Countries: { "*": { a: 1 }, qa: { b: 2 } }, Codes: { "*": { a: 1 } } },
};

test("deleting a used task, connection or schema lists where it is used", () => {
  assert.deepEqual(names(objectDeleteReferences(project, { kind: "resource", id: "bus" })), ["Publish"]);
  assert.deepEqual(names(objectDeleteReferences(project, { kind: "schema", id: "format" })), ["Parse"]);
  assert.deepEqual(names(objectDeleteReferences(project, { kind: "schema", id: "types" })), ["Order.xsd"]);
  // The subtask's call to itself disappears with it and is not counted.
  assert.deepEqual(names(objectDeleteReferences(project, { kind: "task", id: "validate" })), ["Dispatch"]);
  assert.deepEqual(objectDeleteReferences(project, { kind: "resource", id: "idle" }), []);
  assert.deepEqual(objectDeleteReferences(project, { kind: "task", id: "unused" }), []);
  assert.deepEqual(names(environmentDeleteReferences(project, "qa")), ["Countries"]);
});

const flow = () => ({
  ...project,
  tasks: [
    { id: "main", name: "Orders", kind: "subtask", activities: [
      { id: "Start", name: "Start", type: "start", config: {} },
      { id: "Parse", name: "Parse", type: "json", config: {} },
      { id: "Map", name: "Map", type: "mapper", config: { inputMappings: { id: "${Parse.id}", literal: "__mina_constant__:${Parse.id}" } } },
      { id: "Send", name: "Send", type: "http", config: { body: "${Map.body}", url: "/x/${last.id}", note: "Parse" } },
      { id: "Script", name: "Script", type: "command", config: { script: "a = ctx['activities']['Parse']['output']\nb = 'Parse'" } },
    ], transitions: [{ id: "1", source: "Start", target: "Parse" }, { id: "2", source: "Parse", target: "Map" },
      { id: "3", source: "Map", target: "Send", condition: "${Parse.total} > 0 and 'Parse' = 'Parse'" }, { id: "4", source: "Send", target: "Script" }],
    groups: [{ id: "g", name: "Each", type: "for_each", member_activity_ids: ["Map"], config: { source: "${Parse.rows}", indexVariable: "row" } }],
    tracked_fields: [{ name: "order", expression: "${Parse.id}" }] },
    { id: "audit", name: "Audit", kind: "subtask", activities: [{ id: "Log", name: "Log", type: "log", config: { message: "${tasks.main.activities.Parse.output.id} ${Parse.id}" } }], transitions: [] },
    { id: "caller", name: "Caller", kind: "starter", activities: [{ id: "Call", name: "Call", type: "call_task", config: { taskId: "main" } },
      { id: "After", name: "After", type: "log", config: { message: "${activities.Parse.output.id}" } }], transitions: [] },
  ],
  test_suites: { smoke: { cases: [{ mocks: [{ task: "main", activity: "Parse", output: {} }] }] } },
});

test("deleting an activity lists its readers, but not the ones deleted with it", () => {
  const one = activityDeleteReferences(flow(), "main", ["Parse"]);
  assert.deepEqual(names(one), ["Map", "Each", "Map → Send", "Script", "Tracked fields", "Log", "After", "smoke"]);
  // The loop has no other member and the transition loses its source.
  assert.deepEqual(names(activityDeleteReferences(flow(), "main", ["Parse", "Map"])), ["Send", "Script", "Tracked fields", "Log", "After", "Send", "smoke"]);
  assert.deepEqual(activityDeleteReferences(flow(), "main", ["Script"]), []);
});

test("deleting a transition lists what no longer runs or loses its data", () => {
  const rows = transitionDeleteReferences(flow(), "main", "2");
  assert.equal(rows[0].kind, "Not reached");
  assert.ok(rows.some(row => row.name === "Map" && /uses Parse/.test(row.detail)));
  assert.equal(transitionDeleteReferences(flow(), "main", "4").length, 1);
});

test("deleting a loop lists the activities that use its variables", () => {
  const next = flow();
  next.tasks[0].activities[2].config.inputMappings.position = "${vars.row}";
  assert.deepEqual(names(loopDeleteReferences(next, "main", "g")), ["Map"]);
  next.tasks[0].task_variables = [{ name: "row", value: 0 }];
  assert.deepEqual(loopDeleteReferences(next, "main", "g"), []);
});

test("renaming an activity updates every reference in the project and reports what it cannot prove", () => {
  const before = flow(), { project: after, changes, review } = planActivityRename(before, "main", "Parse", "Read Order");
  const main = after.tasks[0], config = id => main.activities.find(item => item.id === id).config;
  assert.equal(main.activities[1].name, "Read-Order");
  assert.deepEqual(config("Map").inputMappings, { id: "${Read-Order.id}", literal: "__mina_constant__:${Parse.id}" });
  assert.equal(config("Script").script, "a = ctx['activities']['Read-Order']['output']\nb = 'Parse'");
  assert.deepEqual(main.transitions.map(edge => [edge.source, edge.target]), [["Start", "Read-Order"], ["Read-Order", "Map"], ["Map", "Send"], ["Send", "Script"]]);
  assert.equal(main.transitions[2].condition, "${Read-Order.total} > 0 and 'Parse' = 'Parse'");
  assert.equal(main.groups[0].config.source, "${Read-Order.rows}");
  assert.equal(main.tracked_fields[0].expression, "${Read-Order.id}");
  // Another task: only the reference that names this task is certain, unless that task calls this one.
  assert.equal(after.tasks[1].activities[0].config.message, "${tasks.main.activities.Read-Order.output.id} ${Parse.id}");
  assert.equal(after.tasks[2].activities[1].config.message, "${activities.Read-Order.output.id}");
  assert.equal(after.test_suites.smoke.cases[0].mocks[0].activity, "Read-Order");
  assert.deepEqual(names(changes), ["Map", "Script", "Each", "Map → Send", "Tracked fields", "Log", "After", "smoke"]);
  assert.deepEqual(names(review), ["Script"]);
  assert.equal(before.tasks[0].activities[1].name, "Parse");
  assert.deepEqual(planActivityRename(before, "main", "Parse", "Parse").changes, []);
  assert.deepEqual(names(planActivityRename(before, "main", "Send", "Post").changes), []);
});

const step = (id, type, config = {}) => ({ id, name: id, type, config });
const make = (id, kind, activities, more = {}) => ({ id, name: id, kind, activities, transitions: [], ...more });
const small = (tasks, more = {}) => ({ active_environment: "local", resources: [], schemas: [], properties: { local: [] }, tasks, ...more });
const call = taskId => step("Call", "call_task", { taskId });

test("a name with a meaning of its own cannot be given to an activity", () => {
  const before = small([make("main", "starter", [step("Parse", "json"), step("Log", "log", { message: "${Parse.id}" })])]);
  for (const name of ["input", "last", "vars", "connections"]) assert.equal(planActivityRename(before, "main", "Parse", name), null);
  assert.ok(planActivityRename(before, "main", "Parse", "Input"));
});

test("references travel with calls: callers, called tasks, property targets and custom functions", () => {
  const log = step("Log", "log", { message: "${Parse.id}" });
  const text = (project, task) => planActivityRename(project, "leaf", "Parse", "Order").project.tasks.find(item => item.id === task).activities.at(-1).config.message;
  const leaf = make("leaf", "subtask", [step("Parse", "json"), call("under")]);
  const tasks = [leaf, make("mid", "subtask", [call("leaf")]), make("top", "starter", [call("mid"), log]), make("under", "subtask", [log]),
    make("other", "starter", [step("Call", "call_task", { dynamicTaskId: "${properties.t}" }), log]), make("apart", "starter", [log])];
  const before = small(tasks, { properties: { local: [{ key: "t", value: "leaf" }] }, custom_functions: [{ name: "f", expression: "${Parse.id}" }] });
  for (const task of ["top", "under", "other"]) assert.equal(text(before, task), "${Order.id}", task);
  assert.equal(text(before, "apart"), "${Parse.id}");
  assert.equal(planActivityRename(before, "leaf", "Parse", "Order").project.custom_functions[0].expression, "${Order.id}");
  // Two activities with the name: the short form is reported, not guessed.
  const both = planActivityRename({ ...before, tasks: [...tasks, make("twin", "starter", [step("Parse", "json")])] }, "leaf", "Parse", "Order");
  assert.deepEqual([both.changes, names(both.review)], [[], ["Log", "Log", "Log", "f"]]);
});

test("a rename leaves text alone and follows plain mapper paths", () => {
  const config = { url: "https://h/activities.Parse", inputMappings: { body: '"activities.Parse finished"', total: { $rule: "if", condition: "${X.a} = '${Parse.id}'", source: "${Parse.total}" }, hello: '"Order ${Parse.id}"' },
    mappings: [{ target: "a", source: "Parse.id" }, { target: "b", source: "activities.Parse.output.id" }, { target: "c", source: "Parser.id" }] };
  const plan = planActivityRename(small([make("main", "starter", [step("Parse", "json"), step("Map", "mapper", config)])]), "main", "Parse", "Order");
  const after = plan.project.tasks[0].activities[1].config;
  assert.equal(after.url, config.url);
  assert.deepEqual(after.inputMappings, { ...config.inputMappings, total: { ...config.inputMappings.total, source: "${Order.total}" }, hello: '"Order ${Order.id}"' });
  assert.deepEqual(after.mappings.map(rule => rule.source), ["Order.id", "activities.Order.output.id", "Parser.id"]);
});

test("deleting an activity finds every form the runtime accepts", () => {
  const tasks = (config, more) => small([make("main", "starter", [step("Parse", "json"), step("X", "log", config), step("Y", "log")], more)]);
  for (const message of ["${activities.Parse}", "${activities.Parse.input.id}", "${tasks.main.activities.Parse.output.id}", '${activities["Parse"].output.id}'])
    assert.deepEqual(names(activityDeleteReferences(tasks({ message }), "main", ["Parse"])), ["X"], message);
  const imported = { transitions: [{ id: "e", source: "X", target: "Y", condition: "$p/id = 1", bw_xpath: { variables: { p: "activities.Parse.output" } } }] };
  assert.deepEqual(names(activityDeleteReferences(tasks({}, imported), "main", ["Parse"])), ["X → Y"]);
});

test("deleting a loop ignores variables another loop sets and finds its current item", () => {
  const loop = (id, members, parent = null) => ({ id, name: id, type: "for_each", member_activity_ids: members, parent_group_id: parent, config: { source: "${input.rows}" } });
  const both = { message: "${vars.index} ${vars.currentElement.id}" };
  const loops = groups => small([make("main", "starter", [step("A", "log"), step("B", "log", both)], { groups })]);
  assert.deepEqual(loopDeleteReferences(loops([loop("L1", ["A"]), loop("L2", ["B"])]), "main", "L1"), []);
  assert.deepEqual(loopDeleteReferences(loops([loop("L1", ["A"]), loop("L2", ["B"], "L1")]), "main", "L1"), []);
  assert.deepEqual(names(loopDeleteReferences(loops([loop("L1", ["A"]), loop("L2", ["B"])]), "main", "L2")), ["B"]);
  const focus = inputMappings => names(loopDeleteReferences(small([make("main", "starter", [step("A", "log", { inputMappings })], { groups: [loop("L1", ["A"])] })]), "main", "L1"));
  assert.deepEqual(focus({ id: "current()/id" }), ["A"]);
  assert.deepEqual(focus({ id: '"current()/id"' }), []);
  assert.deepEqual(focus({ items: { $rule: "for-each", source: "${input.rows}" }, "items.id": "current()/id" }), []);
});

test("deleting a property finds connection, nested, function and property references", () => {
  const before = small([make("main", "starter", [step("X", "log", { inputMappings: { m: "${properties.limits.max}" } }), step("Y", "log", { code: "getModuleProperty('limits')" })])], {
    resources: [{ id: "r", name: "MQ", type: "amqp", config: { host: "${connections.amqp.host}" } }], custom_functions: [{ name: "f", expression: "${properties.limits}" }],
    properties: { local: [{ key: "connections.amqp.host", value: "h" }, { key: "limits", value: "1" }, { key: "copy", value: "${properties.limits}" }] } });
  assert.deepEqual(names(objectDeleteReferences(before, { kind: "property", id: "connections.amqp.host" })), ["MQ"]);
  assert.deepEqual(names(objectDeleteReferences(before, { kind: "property", id: "limits" })), ["X", "Y", "copy", "f"]);
});

test("a task variable takes its tracked fields along", async () => {
  const { planVariableRename } = await vite.ssrLoadModule("/src/studioRefactor.ts");
  const before = small([make("main", "starter", [step("X", "log", { message: "${vars.orderId}" })], { task_variables: [{ name: "orderId", value: 1 }], tracked_fields: [{ name: "order", expression: "${vars.orderId}" }] })]);
  const target = { kind: "variable", taskId: "main", id: "orderId" };
  assert.deepEqual(names(objectDeleteReferences(before, target)), ["X", "order"]);
  assert.equal(planVariableRename(before, target, "id").project.tasks[0].tracked_fields[0].expression, "${vars.id}");
});

test("MCP tool lines follow a Subtask to another package", async () => {
  const main = await read("main.tsx");
  assert.match(main, /const mcpTools = mapMcpTools\(node\.config\.mcpTools/);
});

test("renaming a Subtask keeps calls that name it by path", async () => {
  const { pinTaskCalls } = await vite.ssrLoadModule("/src/studioObjectName.ts");
  const tasks = [{ id: "m", name: "Main", kind: "starter", activities: [{ config: { taskId: "Checks/Validate" } }, { config: { taskId: "v" } }, { config: { taskId: "${properties.x}" } }] },
    { id: "v", name: "Validate", package_path: "Checks", kind: "subtask", activities: [] }];
  assert.deepEqual(pinTaskCalls(tasks, "v")[0].activities.map(item => item.config.taskId), ["v", "v", "${properties.x}"]);
});

test("a rename does not touch a longer name that starts the same", () => {
  const next = flow();
  next.tasks[0].activities[2].config.inputMappings.other = "${Parse-2.id} ${activities.Parse-2.output.id}";
  assert.equal(planActivityRename(next, "main", "Parse", "A").project.tasks[0].activities[2].config.inputMappings.other, "${Parse-2.id} ${activities.Parse-2.output.id}");
});

test("every delete and activity rename asks through the reference pop-up", async () => {
  const main = await read("main.tsx");
  for (const finder of ["activityDeleteReferences", "transitionDeleteReferences", "loopDeleteReferences", "environmentDeleteReferences", "objectDeleteReferences"]) assert.ok(main.includes(finder), finder);
  assert.doesNotMatch(main, /confirm\(`(?:Remove this|Delete)/);
  assert.match(main, /if \(c\.name !== undefined\) return renameActivity\(selected, c\.name\)/);
  for (const file of ["ResourceFolders.tsx", "LookupResources.tsx", "TaskVariablesDialog.tsx", "PropertyEditorDialog.tsx"]) assert.match(await read(file), /askToDelete\(/);
  const dialog = await read("DeleteReferencesDialog.tsx");
  assert.match(dialog, /<ModalLayer onEscape/);
  assert.match(await read("delete-references.css"), /max-height: min\(34rem, calc\(100dvh - 24px\)\)/);
});
