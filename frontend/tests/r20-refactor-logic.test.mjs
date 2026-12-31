// Rename, delete, usage, call map, breakpoint and layout logic with unusual but legal input.
import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent" });
test.after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const refactor = await load("studioRefactor.ts");
const shared = await load("sharedVariableResources.ts");
const deletes = await load("deleteReferences.ts");
const { planActivityRename } = await load("activityRename.ts");
const breakpoints = await load("debugBreakpoints.ts");
const names = await load("studioObjectName.ts");
const { unusedItems } = await load("unusedItems.ts");
const { callMap, callOf, callMapPath } = await load("callMap.ts");
const { arrangeTask } = await load("taskLayout.ts");

const step = (id, config = {}, type = "log") => ({ id, name: id, type, config });
const edge = (source, target, extra = {}) => ({ id: `${source}-${target}`, source, target, ...extra });
const task = (extra = {}) => ({ id: "t", name: "Orders", kind: "starter", activities: [], groups: [], transitions: [], task_variables: [], ...extra });
const project = (tasks, extra = {}) => ({ id: "p", name: "Shop", active_environment: "local", tasks: [tasks].flat(), resources: [], schemas: [], properties: { local: [] }, ...extra });
const property = (key, value = "v", data_type = "string") => ({ key, value, data_type });
const frozen = value => { if (value && typeof value === "object") { Object.values(value).forEach(frozen); Object.freeze(value); } return value; };
const configOf = (plan, id = "Log", at = 0) => plan.project.tasks[at].activities.find(item => item.id === id).config;

/* ------------------------------------------------------------------ property rename */

const renameProperty = (config, from = "topic", to = "queue", extra = [], more = {}) =>
  refactor.planPropertyRename(project(task({ activities: [step("Log", config)] }), { properties: { local: [property(from), ...extra] }, ...more }), from, to);

for (const [label, before, after] of [
  ["a reference inside text", "a ${properties.topic} b", "a ${properties.queue} b"],
  ["several references in one text", "${properties.topic}/${properties.topic}", "${properties.queue}/${properties.queue}"],
  ["getMinaProperty in single quotes", "getMinaProperty('topic')", "getMinaProperty('queue')"],
  ["a longer key that starts the same", "${properties.topic2}", "${properties.topic2}"],
  ["a longer key with a hyphen", "${properties.topic-dlq}", "${properties.topic-dlq}"],
  ["an activity output with the same name", "${topic.id}", "${topic.id}"],
]) test(`property rename: ${label}`, () => {
  assert.equal(configOf(renameProperty({ message: before })).message, after);
});

// BUG: studioRefactor.ts:401 does not follow escaped quotes, which propertyNames.ts:23 and the runtime accept.
test("property rename follows getMinaProperty in a Choose rule, whose source is saved as JSON text", () => {
  const whens = [{ condition: 'getMinaProperty("topic") = "a"', source: "1" }];
  const plan = renameProperty({ inputMappings: { x: { $rule: "choose", whens, source: JSON.stringify(whens) } } });
  assert.equal(plan.error, "");
  assert.doesNotMatch(JSON.stringify(plan.project.tasks), /topic/, "no reference to the old name may stay behind unannounced");
});

// BUG: studioRefactor.ts:401 needs the bracket directly after the name; propertyNames.ts:23 and the runtime allow a space.
test("property rename follows getMinaProperty with a space before the bracket", () => {
  assert.equal(configOf(renameProperty({ message: "getMinaProperty ('topic')" })).message, "getMinaProperty ('queue')");
});

test("property rename keeps constants, samples and OpenAPI documents as they are", () => {
  const config = { a: '__mina_constant__:"${properties.topic}"', constant: "${properties.topic}", openApiDocument: "${properties.topic}", sampleData: "${properties.topic}" };
  assert.deepEqual(configOf(renameProperty(config)), config);
});
test("property rename reports a note but still renames", () => {
  const plan = renameProperty({ description: "Reads properties.topic at night" });
  assert.equal(plan.error, "");
  assert.equal(plan.warnings.length, 1);
});
test("property rename refuses a reference in a script and leaves the project out", () => {
  const plan = renameProperty({ script: "x = '${properties.topic}'" });
  assert.match(plan.error, /Orders \/ Log · script/);
  assert.equal(plan.project, null);
});
test("a property named like an Object member can be renamed", () => {
  assert.equal(configOf(renameProperty({ m: "${properties.constructor}" }, "constructor", "toString")).m, "${properties.toString}");
});
test("a property in regular-expression characters does not match other keys", () => {
  assert.equal(configOf(renameProperty({ m: "${properties.aXb} getMinaProperty('aXb')" }, "a.b", "c")).m, "${properties.aXb} getMinaProperty('aXb')");
});
test("a path inside a JSON property keeps its path after a rename", () => {
  assert.equal(configOf(renameProperty({ m: "${properties.limits.max[1].id}" }, "limits", "bounds")).m, "${properties.bounds.max[1].id}");
});
for (const [name, wrong] of [["empty", ""], ["blank", "   "], ["the same", "topic"], ["with a space", "a b"], ["with two dots", "a..b"], ["ending in a dot", "a."],
  ["with a brace", "a}b"], ["non-ASCII", "größe"], ["taken", "other"], ["the parent of a key", "deep"], ["the child of a key", "other.x"]])
  test(`property rename refuses a name that is ${name}`, () => {
    const plan = renameProperty({}, "topic", wrong, [property("other"), property("deep.a")]);
    assert.notEqual(plan.error, "");
    assert.equal(plan.project, null);
  });
test("property rename does not change its input", () => {
  const source = frozen(project(task({ activities: [step("Log", { m: "${properties.topic}" })], transitions: [edge("Log", "Log", { condition: "${properties.topic} = 1" })] }), { properties: { local: [property("topic")], test: [property("topic", "x")] } }));
  const { project: next } = refactor.planPropertyRename(source, "topic", "queue");
  assert.equal(next.tasks[0].transitions[0].condition, "${properties.queue} = 1");
  assert.deepEqual(next.properties.test, [property("queue", "x")]);
});
test("property rename leaves untouched tasks and connections the same objects", () => {
  const source = project([task({ activities: [step("Log", { m: "${properties.topic}" })] }), task({ id: "u", name: "Other", activities: [step("Log", { m: "x" })] })],
    { properties: { local: [property("topic")] }, resources: [{ id: "r", name: "R", config: { url: "x" } }] });
  const { project: next } = refactor.planPropertyRename(source, "topic", "queue");
  assert.equal(next.tasks[1], source.tasks[1]);
  assert.equal(next.resources[0], source.resources[0]);
});
test("a swap of two property names in the editor is refused, never half done", () => {
  const source = project(task(), { properties: { local: [property("a", "1"), property("b", "2")] } });
  const plan = refactor.planPropertyEditorSave(source, "local", [property("b", "1"), property("a", "2")], ["a", "b"]);
  assert.match(plan.error, /already exists/);
  assert.equal(plan.project, null);
});
test("the editor renames, deletes, adds and edits in one save", () => {
  const source = project(task({ activities: [step("Log", { m: "${properties.a}" })] }), { properties: { local: [property("a", "1"), property("gone")], test: [property("a", "9")] } });
  const plan = refactor.planPropertyEditorSave(source, "local", [property("b", "10"), property("new", "${properties.b}")], ["a", undefined]);
  assert.equal(plan.error, "");
  assert.equal(configOf(plan).m, "${properties.b}");
  assert.deepEqual(plan.project.properties, { local: [property("b", "10"), property("new", "${properties.b}")], test: [property("b", "9")] });
});

/* ------------------------------------------------------------------ content search */

const search = (value, query, options) => refactor.searchProjectContent(value, query, options);
test("content search ignores a query of one character and of spaces", () => {
  const source = project(task({ activities: [step("Log", { m: "a   b" })] }));
  for (const query of ["", "a", "   "]) assert.equal(search(source, query).total, 0);
});
test("content search counts past its limit", () => {
  const source = project(task({ activities: Array.from({ length: 8 }, (_, index) => step(`L${index}`, { m: "needle" })) }));
  const found = search(source, "needle", { limit: 3 });
  assert.deepEqual([found.rows.length, found.total], [3, 8]);
});
test("content search honours Match case", () => {
  const source = project(task({ activities: [step("Log", { m: "Needle" })] }));
  assert.deepEqual([search(source, "needle").total, search(source, "needle", { matchCase: true }).total], [1, 0]);
});
test("content search never shows a secret setting or a password property", () => {
  const source = project(task({ activities: [step("Log", { jwtSecret: "hunter22", apiKey: "hunter22" })] }),
    { resources: [{ id: "r", name: "R", config: { password: "hunter22" } }], properties: { local: [property("x", "hunter22", "password"), property("db.password", "hunter22")] } });
  assert.equal(search(source, "hunter22").total, 0);
});
for (const environment of ["prod", "Production"]) test(`content search leaves out the values of ${environment}`, () => {
  assert.equal(search(project(task(), { properties: { [environment]: [property("host", "live-host")] } }), "live-host").total, 0);
});
// BUG: studioRefactor.ts:58 only knows prod and production; studioObjectName.ts:78 and backend main.py:627 also treat these as production.
for (const environment of ["PRD", "prod-eu", "eu_prod2"]) test(`content search leaves out the values of ${environment}, a production environment`, () => {
  assert.equal(names.studioEnvironmentEnabled(environment), false);
  assert.equal(search(project(task(), { properties: { [environment]: [property("host", "live-host")] } }), "live-host").total, 0);
});
test("content search points at the exact Input field, also for a repeated target", () => {
  const source = project(task({ activities: [step("Log", { inputMappings: { "a.b": "needle1", $occurrences: [{ target: "x.y", occurrenceId: "o1", source: "needle2" }] } })] }));
  assert.deepEqual(search(source, "needle").rows.map(row => row.location.field), [{ path: "a.b", occurrenceId: undefined }, { path: "x.y", occurrenceId: "o1" }]);
});

/* ------------------------------------------------------------------ variable rename */

const withVariable = (name, extra = {}) => project(task({ task_variables: [{ name, value: 0 }, { name: "other", value: 1 }], ...extra }));
const renameVariable = (source, from, to) => refactor.planVariableRename(source, { kind: "variable", taskId: "t", id: from }, to);

for (const [label, before, after] of [
  ["a field of it", "${vars.total.sum}", "${vars.amount.sum}"], ["an index of it", "${vars.total[1]}", "${vars.amount[1]}"],
  ["two uses", "${vars.total}-${vars.total}", "${vars.amount}-${vars.amount}"], ["a longer name", "${vars.totals}", "${vars.totals}"],
  ["another activity's field", "${Read.vars.total}", "${Read.vars.total}"],
]) test(`variable rename: ${label}`, () => {
  const plan = renameVariable(withVariable("total", { activities: [step("Log", { message: before })] }), "total", "amount");
  assert.equal(plan.error, "");
  assert.equal(configOf(plan).message, after);
});
test("a variable named constructor can be renamed and does not disturb others", () => {
  const plan = renameVariable(withVariable("constructor", { activities: [step("Log", { m: "${vars.constructor}" })] }), "constructor", "builder");
  assert.equal(configOf(plan).m, "${vars.builder}");
  assert.deepEqual(plan.project.tasks[0].task_variables.map(item => item.name), ["builder", "other"]);
});
test("a variable rename follows the output name of an activity and of its error policy", () => {
  const plan = renameVariable(withVariable("total", { activities: [step("Log", { outputName: "total", errorPolicy: { outputVariable: "total" } })] }), "total", "amount");
  assert.deepEqual(configOf(plan), { outputName: "amount", errorPolicy: { outputVariable: "amount" } });
});
test("a variable rename refuses an XPath variable of the same name", () => {
  const plan = renameVariable(withVariable("total", { activities: [step("Log", { m: "$total > 1" })] }), "total", "amount");
  assert.match(plan.error, /Update them by hand/);
});
test("a variable of another task keeps its name", () => {
  const source = project([task({ task_variables: [{ name: "total" }] }), task({ id: "u", name: "U", task_variables: [{ name: "total" }], activities: [step("Log", { m: "${vars.total}" })] })]);
  const plan = renameVariable(source, "total", "amount");
  assert.equal(plan.project.tasks[1], source.tasks[1]);
});
const loop = (extra = {}, config = {}) => ({ id: "g", name: "Each", type: "for_each", member_activity_ids: ["Log"], config: { source: "${last}", ...config }, ...extra });
// BUG: studioRefactor.ts:257 leaves out currentIndex and currentElement, which the runtime (runtime.py:697, 959) and
// loopVariableNames (deleteReferences.ts:107) set next to a custom name. The rename then redirects the loop's own value.
for (const [name, config] of [["currentIndex", { indexVariable: "i" }], ["currentElement", { currentElementName: "item" }]])
  test(`a task variable named ${name} is not confused with the one a loop sets`, () => {
    const source = withVariable(name, { activities: [step("Log", { m: `\${vars.${name}}` })], groups: [loop({}, config)] });
    assert.ok(deletes.loopVariableNames(source.tasks[0].groups[0]).includes(name), "the loop sets it for its members");
    assert.match(renameVariable(source, name, "mine").error, /loop in this task sets its own/);
  });
// BUG: studioRefactor.ts:261 counts index and currentElement for every group, also one that is no loop and sets neither.
test("a variable named index can be renamed when the task only has a scope group", () => {
  const source = withVariable("index", { activities: [step("Log", { m: "${vars.index}" })], groups: [loop({ type: "scope" }, {})] });
  assert.deepEqual(deletes.loopVariableNames(source.tasks[0].groups[0]), []);
  assert.equal(renameVariable(source, "index", "position").error, "");
});
test("saving variables: a chain, an unused rename, a deletion and a new one together", () => {
  const source = project(task({ task_variables: ["a", "b", "idle", "gone"].map(name => ({ name })), activities: [step("Log", { m: "${vars.a}/${vars.b}" })] }));
  const plan = refactor.planTaskVariablesSave(source, "t", ["b", "gone", "free", "new"].map(name => ({ name })), ["a", "b", "idle", undefined]);
  assert.equal(plan.error, "");
  assert.equal(configOf(plan).m, "${vars.b}/${vars.gone}");
  assert.deepEqual(plan.project.tasks[0].task_variables.map(item => item.name), ["b", "gone", "free", "new"]);
});
test("saving a swap of two used variables is refused", () => {
  const source = project(task({ task_variables: [{ name: "a" }, { name: "b" }], activities: [step("Log", { m: "${vars.a}${vars.b}" })] }));
  const plan = refactor.planTaskVariablesSave(source, "t", [{ name: "b" }, { name: "a" }], ["a", "b"]);
  assert.match(plan.error, /already exists/);
  assert.equal(plan.project, null);
});

/* ------------------------------------------------------------------ shared variables */

const counter = { id: "s1", name: "counter", scope: "application" };
for (const [text, name] of [['__mina_constant__:"counter"', "counter"], ['"counter"', "counter"], ["'counter'", "counter"], [" counter ", "counter"],
  ["true", undefined], ["null", undefined], ["'", undefined], ['"broken', undefined], ["__mina_constant__:5", undefined], ["${vars.x}", undefined], ["", undefined], [5, undefined], ["größe", undefined]])
  test(`shared variable binding ${JSON.stringify(text)} names ${name}`, () => assert.equal(shared.literalVariableBinding(text), name));
test("a shared variable is found by resource, not by an old name beside it", () => {
  assert.equal(shared.sharedVariableForConfig({ sharedVariableId: "s2", name: "counter" }, [counter]), undefined);
  assert.equal(shared.sharedVariableForConfig({ sharedVariableId: "s1" }, [counter]), counter);
});
test("the same shared name in both scopes stays two variables", () => {
  const job = { name: "counter", scope: "job" };
  assert.equal(shared.sharedVariableForConfig({ name: "counter", scope: "Job" }, [counter, job]), job);
  assert.equal(shared.sharedVariableForConfig({ name: "counter" }, [counter, job]), counter);
});
test("binding a shared variable removes the old name and scope and keeps the value mapping", () => {
  const config = frozen({ operation: "set_shared_variable", name: "x", scope: "job", inputMappings: { name: "x", scope: "job", value: "${last}" }, inputMappingTypes: { name: "string", value: "any" } });
  assert.deepEqual(shared.bindSharedVariableConfig(config, counter), { operation: "set_shared_variable", sharedVariableId: "s1", inputMappings: { value: "${last}" }, inputMappingTypes: { value: "any" } });
});
test("shared variable usages skip library tasks and other activities", () => {
  const get = step("Get", { operation: "get_shared_variable", sharedVariableId: "s1" }, "basic"), set = step("Set", { operation: "set_shared_variable", name: "counter" }, "basic");
  const rows = shared.sharedVariableUsages([task({ activities: [get, set, step("Log", { sharedVariableId: "s1" })] }), task({ id: "l", library_origin: {}, activities: [get] })], [counter], "s1");
  assert.deepEqual(rows.map(row => [row.name, /sets/.test(row.detail)]), [["Get", false], ["Set", true]]);
});

/* ------------------------------------------------------------------ activity rename */

const renamed = (config, from = "Read", to = "Fetch", extra = {}) =>
  planActivityRename(project(task({ activities: [step(from), step("Log", config)], transitions: [edge(from, "Log")], ...extra })), "t", from, to);
for (const [before, after] of [
  ["${Read.id}", "${Fetch.id}"], ["${Read}", "${Fetch}"], ["${Read[1].id}", "${Fetch[1].id}"], ["${ Read.id }", "${ Fetch.id }"],
  ["${activities.Read.output.id}", "${activities.Fetch.output.id}"], ['${activities["Read"].output}', '${activities["Fetch"].output}'],
  ["${tasks.t.activities.Read.output}", "${tasks.t.activities.Fetch.output}"], ["${tasks.u.activities.Read.output}", "${tasks.u.activities.Read.output}"],
  ["${Read-All.id}", "${Read-All.id}"], ["${ReadAll.id}", "${ReadAll.id}"], ["${read.id}", "${read.id}"], ["${Log.Read}", "${Log.Read}"],
  ["Read the order", "Read the order"], ['__mina_constant__:"${Read.id}"', '__mina_constant__:"${Read.id}"'],
]) test(`activity rename: ${before} becomes ${after}`, () => assert.equal(configOf(renamed({ inputMappings: { message: before } })).inputMappings.message, after));
test("an activity rename moves transitions, group members and test suites along", () => {
  const source = project(task({ activities: [step("Read"), step("Log")], transitions: [edge("Read", "Log"), edge("Log", "Read")], groups: [loop({ member_activity_ids: ["Read", "Log"] })] }),
    { test_suites: { S: { cases: [{ task: "t", mocks: [{ task: "t", activity: "Read" }, { task: "u", activity: "Read" }] }] } } });
  const { project: next } = planActivityRename(frozen(source), "t", "Read", "Fetch");
  assert.deepEqual(next.tasks[0].transitions.map(item => [item.source, item.target]), [["Fetch", "Log"], ["Log", "Fetch"]]);
  assert.deepEqual(next.tasks[0].groups[0].member_activity_ids, ["Fetch", "Log"]);
  assert.deepEqual(next.test_suites.S.cases[0].mocks.map(row => row.activity), ["Fetch", "Read"]);
});
test("an activity named constructor can be renamed", () => {
  const plan = renamed({ m: "${constructor.id}" }, "constructor", "Build");
  assert.equal(configOf(plan).m, "${Build.id}");
});
test("a rename to a name that starts with a digit keeps the reference whole", () => {
  assert.equal(configOf(renamed({ m: "${Read.id}" }, "Read", "2nd-Read")).m, "${2nd-Read.id}");
});
test("a quoted value equal to the name in a condition is not a reference", () => {
  const plan = renamed({}, "Read", "Fetch", { transitions: [edge("Read", "Log", { condition: '${Read.state} = "Read" and ${Read.x} = "${Read.id}"' })] });
  assert.equal(plan.project.tasks[0].transitions[0].condition, '${Fetch.state} = "Read" and ${Fetch.x} = "${Read.id}"');
});
// BUG: activityRename.ts:47 also follows an old name that never meant the activity (reservedReferenceNames). Studio
// asks the user to rename such an activity, and the rename then redirects the job input or previous output to it.
for (const name of ["input", "last", "vars", "properties"]) test(`renaming an activity called ${name} leaves \${${name}...} its own meaning`, () => {
  assert.equal(configOf(renamed({ inputMappings: { m: `\${${name}.id}` } }, name, "Receive")).inputMappings.m, `\${${name}.id}`);
});

/* ------------------------------------------------------------------ deletes */

const references = (tasks, ids, extra) => deletes.activityDeleteReferences(project(tasks, extra), "t", ids);
test("deleting an activity lists the follower that reads the previous output", () => {
  const rows = references(task({ activities: [step("Read"), step("Log", { m: "${last.id}" })], transitions: [edge("Read", "Log")] }), ["Read"]);
  assert.deepEqual(rows.map(row => [row.name, row.kind]), [["Log", "Previous output"]]);
});
test("deleting reader and source together lists nothing", () => {
  assert.deepEqual(references(task({ activities: [step("Read"), step("Log", { m: "${Read.id}" })], transitions: [edge("Read", "Log")] }), ["Read", "Log"]), []);
});
test("deleting an activity names the test suites that mock it", () => {
  const rows = references(task({ activities: [step("Read")] }), ["Read"], { test_suites: { Nightly: { cases: [{ task: "t", mocks: [{ task: "t", activity: "Read" }] }] }, Other: { cases: [{ task: "t" }] } } });
  assert.deepEqual(rows.map(row => row.name), ["Nightly"]);
});
test("deleting an unknown activity or one of a library task is harmless", () => {
  assert.deepEqual(references(task({ activities: [step("Read")] }), ["Nope"]), []);
  assert.deepEqual(references(task({ library_origin: { alias: "l" }, activities: [step("Read"), step("Log", { m: "${Read}" })] }), ["Read"]), []);
});
test("deleting a transition in a circle ends and lists the activity that is cut off", () => {
  const source = project(task({ activities: ["A", "B", "C"].map(id => step(id)), transitions: [edge("A", "B"), edge("B", "C"), edge("C", "B")] }));
  assert.deepEqual(deletes.transitionDeleteReferences(source, "t", "A-B"), []);
  assert.deepEqual(deletes.transitionDeleteReferences(source, "t", "B-C").map(row => [row.name, row.kind]), [["C", "Not reached"]]);
});
test("a transition is not reported as losing data when another route supplies it", () => {
  const activities = [step("Read"), step("A"), step("B"), step("Log", { inputMappings: { m: "${Read.id}" } })];
  const routes = [edge("Read", "A"), edge("Read", "B"), edge("A", "Log"), edge("B", "Log")];
  assert.deepEqual(deletes.transitionDeleteReferences(project(task({ activities, transitions: routes })), "t", "A-Log"), []);
  const [lost] = deletes.transitionDeleteReferences(project(task({ activities, transitions: routes.filter(item => item.id !== "Read-B") })), "t", "Read-A").filter(row => row.name === "Log");
  assert.match(lost.detail, /uses Read/);
});
test("deleting the inner of two loops leaves the readers of the outer loop alone", () => {
  const groups = [loop({ id: "outer", member_activity_ids: ["Out"] }, { currentElementName: "order" }), loop({ id: "inner", parent_group_id: "outer", member_activity_ids: ["In"] }, { currentElementName: "row" })];
  const source = project(task({ groups, activities: [step("Out", { m: "${vars.order.id}" }), step("In", { m: "${vars.order.id} ${vars.row.id}" })] }));
  assert.deepEqual(deletes.loopDeleteReferences(source, "t", "inner").map(row => [row.name, /uses (.*)$/.exec(row.detail)[1]]), [["In", "row"]]);
  assert.deepEqual(deletes.loopDeleteReferences(source, "t", "outer").map(row => row.name).sort(), ["In", "Out"]);
});
test("a loop with the same variable name as the task variable is not reported", () => {
  const source = project(task({ task_variables: [{ name: "index" }], groups: [loop({ type: "while" })], activities: [step("Log", { m: "${vars.index}" })] }));
  assert.deepEqual(deletes.loopDeleteReferences(source, "t", "g"), []);
});
// BUG: deleteReferences.ts:126 follows parents without a guard. taskLayout.ts:89 and line 120 allow for such a damaged project.
test("deleting a loop works when two loops name each other as parent", () => {
  const groups = [loop({ id: "a", parent_group_id: "b" }), loop({ id: "b", parent_group_id: "a" })];
  assert.doesNotThrow(() => deletes.loopDeleteReferences(project(task({ groups, activities: [step("Log", { m: "${vars.index}" })] })), "t", "a"));
});
for (const [type, config, expected] of [["while", {}, ["index", "currentIndex"]], ["repeat", { indexVariable: " n " }, ["n", "currentIndex"]], ["scope", { localVariables: [{ name: "x" }, { name: "" }, null] }, ["x"]],
  ["for_each", { itemVariable: "row", accumulateOutput: true }, ["index", "currentIndex", "row", "currentElement", "gResults"]]])
  test(`a ${type} group declares ${expected.join(", ")}`, () => assert.deepEqual(deletes.loopVariableNames(loop({ type }, config)), expected));
test("deleting an environment lists only the tables with values for it", () => {
  const source = project(task(), { lookup_tables: { A: { "*": { x: 1 }, test: { x: 2, y: 3 } }, B: { test: {} }, C: { "*": { z: 1 } } } });
  assert.deepEqual(deletes.environmentDeleteReferences(source, "test").map(row => [row.name, /^2 values/.test(row.detail)]), [["A", true]]);
});

/* ------------------------------------------------------------------ breakpoints */

const point = (activity_id, phase = "before", extra = {}) => ({ task_id: "t", activity_id, phase, mode: "pause", condition: "", every: 1, log_expression: "", ...extra });
test("both phases are completed first and removed only when both are set", () => {
  const one = breakpoints.toggleBreakpointRules([point("A", "after", { condition: "x" })], "t", "A", "both");
  assert.deepEqual(one.map(rule => [rule.phase, rule.condition]), [["after", "x"], ["before", ""]]);
  assert.deepEqual(breakpoints.toggleBreakpointRules(one, "t", "A", "both"), []);
});
test("a breakpoint of the same activity name in another task is kept", () => {
  const other = { ...point("A"), task_id: "u" };
  assert.deepEqual(breakpoints.toggleBreakpointRules([other, point("A")], "t", "A", "before"), [other]);
});
test("breakpoint keys cannot collide for names with separators", () => {
  assert.notEqual(breakpoints.breakpointKey({ task_id: "a,b", activity_id: "c", phase: "before" }), breakpoints.breakpointKey({ task_id: "a", activity_id: "b,c", phase: "before" }));
});
const activities = (...ids) => [{ id: "t", activities: ids.map(id => ({ id })) }];
// BUG: debugBreakpoints.ts:42 looks ids up in a plain object, so constructor finds Object's own function.
test("a breakpoint on an activity named constructor survives the rename of another activity", () => {
  const rules = breakpoints.followRenamedActivities([point("constructor")], activities("constructor", "Old"), activities("constructor", "New"));
  assert.equal(rules[0].activity_id, "constructor");
});
test("a renamed activity takes its breakpoint and the expressions that read it along", () => {
  const rules = breakpoints.followRenamedActivities([point("Old"), point("Log", "after", { condition: "${Old.id} = 1", log_expression: "${Older.id}" })], activities("Old", "Log"), activities("New", "Log"));
  assert.deepEqual(rules.map(rule => [rule.activity_id, rule.condition, rule.log_expression]), [["New", "", ""], ["Log", "${New.id} = 1", "${Older.id}"]]);
});

/* ------------------------------------------------------------------ names */

for (const [value, expected] of [["  My  Task ", "My-Task"], ["", ""], ["Größe", "Größe"], ["a\tb\nc", "a-b-c"]])
  test(`object name ${JSON.stringify(value)}`, () => assert.equal(names.studioObjectName(value), expected));
for (const [value, expected] of [["Read order", "Read-order"], ["a -- b", "a-b"], ["-x-", "x"], ["", "Activity"], [undefined, "Activity"], ["***", "Activity"], ["constructor", "constructor"]])
  test(`activity reference name of ${JSON.stringify(value)}`, () => assert.equal(names.activityReferenceName(value), expected));
test("names conflict regardless of case, spaces and Unicode form", () => {
  const workspace = { tasks: [{ id: "1", name: "Größe Übersicht", package_path: "Sales" }], resources: [], schemas: [] };
  assert.match(names.workspaceNameConflict(workspace, "grO\u0308ße u\u0308bersicht", "sales"), /already exists/);
  assert.equal(names.workspaceNameConflict(workspace, "Größe Übersicht", "Default"), "");
  assert.equal(names.workspaceNameConflict(workspace, "Größe Übersicht", "Sales", { category: "tasks", id: "1" }), "");
  assert.match(names.workspaceNameConflict(workspace, "Größe Übersicht", "Sales", { category: "schemas", id: "1" }), /task named/);
  assert.notEqual(names.workspaceNameConflict(workspace, "  ", "Sales"), "");
});
for (const [value, previous, expected] of [["Order", "", "Order.xsd"], ["Order.XSD", "a.xsd", "Order.XSD"], ["Order", "old.json", "Order.json"], ["Order.v2", "x.xsd", "Order.v2.xsd"], ["", "x.json", ""]])
  test(`schema name ${value || "(empty)"} after ${previous || "nothing"}`, () => assert.equal(names.schemaObjectName(value, previous), expected));
test("a Subtask name used in two packages is ambiguous without its path", () => {
  const tasks = ["Sales", "Stock"].map((package_path, index) => ({ id: `s${index}`, name: "Save", kind: "subtask", package_path }));
  assert.equal(names.resolveWorkspaceSubtask(tasks, "save"), undefined);
  assert.equal(names.resolveWorkspaceSubtask(tasks, "stock/SAVE").id, "s1");
  assert.equal(names.resolveWorkspaceSubtask(tasks, "s0").id, "s0");
});
test("MCP tool lines keep their description, blank lines and dollar signs", () => {
  assert.equal(names.mapMcpTools(" Save | Costs $1 | x\n\nLoad", name => name === "Save" ? "$&-id" : name), " $&-id | Costs $1 | x\n\nLoad");
});
test("pinning calls changes only the calls of that Subtask", () => {
  const tasks = [{ id: "s", name: "Save", kind: "subtask", activities: [] }, { ...task(), activities: [step("Call", { taskId: "Default/save" }, "call_task"), step("Else", { taskId: "Load" }, "call_task")] }];
  const next = names.pinTaskCalls(frozen(tasks), "s");
  assert.equal(next[0], tasks[0]);
  assert.deepEqual(next[1].activities.map(item => item.config.taskId), ["s", "Load"]);
});
for (const [name, enabled] of [["prod", false], ["PRD", false], ["prod-eu", false], ["eu_prod2", false], ["Production EU", false], ["pre-prod", true], ["non prod", true], ["product", true], ["reproduction", true], ["test", true], ["preprod", true], ["pre-prod-prod", false]])
  test(`${name} ${enabled ? "can" : "cannot"} be used to run`, () => assert.equal(names.studioEnvironmentEnabled(name), enabled));

/* ------------------------------------------------------------------ call map */

const call = (id, taskId) => step(id, { taskId }, "call_task"), sub = (id, ...calls) => ({ id, name: id, kind: "subtask", activities: calls });
test("a Subtask is found by name in any case and with spaces, but not when two match", () => {
  const tasks = [sub("Save-Order"), { ...sub("x"), name: "Twin", package_path: "A" }, { ...sub("y"), name: "Twin", package_path: "B" }];
  assert.equal(callOf(tasks, call("C", " save order ")).target.id, "Save-Order");
  assert.equal(callOf(tasks, call("C", "b/twin")).target.id, "y");
  assert.equal(callMapPath(tasks[0]), "Default/Save-Order");
});
test("a call chosen while the job runs is dynamic and not missing", () => {
  const map = callMap([{ ...task(), activities: [step("C", { dynamicTaskId: "${last.task}" }, "call_task"), call("D", "gone")] }]);
  assert.deepEqual([map.dynamic, map.missing, map.rows.map(row => row.note)], [1, 1, [undefined, "dynamic", "missing"]]);
});
test("Subtasks that only call each other are listed once, as not reached", () => {
  const map = callMap([task(), sub("a", call("C", "b")), sub("b", call("C", "a"))]);
  assert.deepEqual([map.unreached, map.recursion, map.firstUnreached], [2, 1, 1]);
  assert.deepEqual(map.rows.slice(1).map(row => [row.task.id, row.note]), [["a", undefined], ["b", undefined], ["a", "recursion"]]);
});
test("a Subtask that calls itself is recursion, one called twice is repeated only when it has calls", () => {
  assert.equal(callMap([sub("a", call("C", "a"))]).recursion, 1);
  const map = callMap([{ ...task(), activities: [call("1", "a"), call("2", "a"), call("3", "leaf"), call("4", "leaf")] }, sub("a", call("C", "leaf")), sub("leaf")]);
  assert.deepEqual(map.rows.map(row => row.note), [undefined, undefined, undefined, "repeated", undefined, undefined]);
});
test("row keys of the call map are unique", () => {
  const { rows } = callMap([{ ...task(), activities: [call("1", "a"), call("2", "a")] }, sub("a", call("C", "b"), call("D", "b")), sub("b")]);
  assert.equal(new Set(rows.map(row => row.key)).size, rows.length);
});

/* ------------------------------------------------------------------ unused items */

const unused = source => unusedItems(source).map(row => `${row.kind}:${row.name}`);
test("an unused connection, schema, Subtask and property are reported once each", () => {
  const source = project([task(), { ...sub("s"), name: "Save" }], { resources: [{ id: "r", name: "Db", config: {} }], schemas: [{ id: "x", name: "Order.xsd", content: "" }], properties: { local: [property("idle")], test: [property("idle")] } });
  assert.deepEqual(unused(source).sort(), ["Connection:Db", "Property:idle", "Schema:Order.xsd", "Task:Save"]);
});
test("a Subtask that only calls itself is unused", () => {
  assert.deepEqual(unused(project([task(), sub("s", call("C", "s"))])), ["Task:s"]);
});
test("runtime settings and library objects are never unused", () => {
  assert.deepEqual(unused(project([task(), { ...sub("s"), library_origin: { alias: "l" } }], { properties: { local: [property("runtime.logs"), property("advanced.retry")] } })), []);
});
test("a property read by name in a script, by a function or by another property is used", () => {
  const source = project(task({ activities: [step("Log", { script: "x = props['a.key']" })] }), { custom_functions: [{ name: "f", expression: "${properties.b.key}" }], properties: { local: [property("a.key"), property("b.key", "${properties.c.key}"), property("c.key")] } });
  assert.deepEqual(unused(source), []);
});
test("a schema another schema includes is used", () => {
  assert.deepEqual(unused(project(task(), { schemas: [{ id: "a", name: "Types.xsd", content: "" }, { id: "b", name: "Order.xsd", content: '<xs:include schemaLocation="Types.xsd"/>' }] })), ["Schema:Order.xsd"]);
});

/* ------------------------------------------------------------------ layout */

const at = (id, type = "log", x = 0, y = 0) => ({ id, type, position: { x, y } });
const overlap = (points, width = 104, height = 94) => points.flatMap((a, index) => points.slice(index + 1).filter(b => Math.abs(a.x - b.x) < width && Math.abs(a.y - b.y) < height));
let seed = 7;
const random = limit => { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.floor(seed / 65536) % limit; };
test("random tasks, with circles and nested groups, never overlap and place every activity", () => {
  for (let round = 0; round < 60; round++) {
    const count = 1 + random(14), items = Array.from({ length: count }, (_, index) => at(`a${index}`, index ? "log" : "start", random(900), random(900)));
    const edges = Array.from({ length: random(count * 2) }, () => ({ source: `a${random(count)}`, target: `a${random(count)}` }));
    const members = items.map(item => item.id), inner = members.filter(() => !random(4)), outer = members.filter(id => !inner.includes(id) && !random(3));
    const groups = [{ id: "outer", member_activity_ids: outer, position: { x: 0, y: 0 } }, { id: "inner", member_activity_ids: inner, parent_group_id: "outer", position: { x: 0, y: 0 } }];
    const result = arrangeTask(items, edges, groups);
    assert.deepEqual(Object.keys(result.activities).sort(), members.sort(), `round ${round}`);
    assert.deepEqual(overlap(Object.values(result.activities)), [], `round ${round}`);
    assert.ok(result.groups.inner.x > result.groups.outer.x && result.groups.inner.y > result.groups.outer.y, "the inner group lies inside the outer");
  }
});
test("every transition of a task without circles points to the right", () => {
  for (let round = 0; round < 40; round++) {
    const count = 2 + random(12), items = Array.from({ length: count }, (_, index) => at(`a${index}`, "log", random(900), random(900)));
    const edges = Array.from({ length: count }, () => { const from = random(count - 1); return { source: `a${from}`, target: `a${from + 1 + random(count - from - 1)}` }; });
    const { activities: placed } = arrangeTask(items, edges);
    for (const { source, target } of edges) assert.ok(placed[source].x < placed[target].x, `round ${round}: ${source} → ${target}`);
  }
});
test("activities named constructor and unicode names are placed like any other", () => {
  const { activities: placed } = arrangeTask([at("constructor", "start"), at("prüfen"), at("toString", "end")], [{ source: "constructor", target: "prüfen" }, { source: "prüfen", target: "toString" }]);
  assert.ok(placed.constructor.x < placed["prüfen"].x && placed["prüfen"].x < placed.toString.x);
});
test("an empty task, a transition to nowhere and groups that contain each other do not fail", () => {
  assert.deepEqual(arrangeTask([], []), { activities: {}, groups: {} });
  assert.deepEqual(Object.keys(arrangeTask([at("a")], [{ source: "a", target: "gone" }, { source: "a", target: "a" }]).activities), ["a"]);
  const position = { x: 0, y: 0 };
  assert.deepEqual(Object.keys(arrangeTask([at("a")], [], [{ id: "x", member_activity_ids: ["a"], parent_group_id: "y", position }, { id: "y", member_activity_ids: [], parent_group_id: "x", position }]).groups).sort(), ["x", "y"]);
});
test("arranging twice changes nothing", () => {
  const items = ["a", "b", "c", "d"].map((id, index) => at(id, index ? "log" : "start", index * 10, 50 - index)), edges = [["a", "b"], ["a", "c"], ["b", "d"], ["c", "d"]].map(([source, target]) => ({ source, target }));
  const first = arrangeTask(items, edges).activities;
  assert.deepEqual(arrangeTask(items.map(item => ({ ...item, position: first[item.id] })), edges).activities, first);
});
