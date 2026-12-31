// Sub Task properties (name/value pairs beside the input), Start without an Input tab, and earlier Studio fixes.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test, { after } from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const props = await load("callProperties.ts");
const editor = await load("ActivityEditor.tsx");
const read = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");

const step = (id, type, config = {}) => ({ id, name: id, type, position: { x: 0, y: 0 }, config });
const task = (id, kind, ...activities) => ({ id, name: id, kind, activities,
  transitions: activities.slice(1).map((item, index) => ({ id: `t${index}`, source: activities[index].id, target: item.id, type: "success" })), groups: [] });
const schema = JSON.stringify({ type: "object", required: ["order"], properties: { order: { type: "string" } } });
const child = task("Child", "subtask", step("Start", "start", { interfaceSchemaText: schema }), step("Work", "log"), step("End", "end"));
const caller = inputMappings => task("Main", "starter", step("Tick", "timer"), step("Call", "call_task", { taskId: "Child", inputMappings }));
const keys = fields => fields.map(field => field.key);
const inputs = mappings => { const main = caller(mappings); return editor.mappingImpactFields(main.activities[1], main, [main, child], [], []).input; };

test("a call always offers optional properties beside the Sub Task input", () => {
  const rows = inputs({});
  assert.deepEqual(rows.filter(row => row.path === "order" || row.path.startsWith("$properties")).map(row => row.path), ["order", "$properties"]);
  assert.ok(!rows.find(row => row.path === "$properties").required);
  const mapped = inputs({ "$properties.0": "{}", "$properties.2.name": "orderId" }).map(row => row.path).filter(path => path.startsWith("$"));
  assert.deepEqual(mapped, ["$properties", "$properties.0", "$properties.0.name", "$properties.0.value", "$properties.2", "$properties.2.name", "$properties.2.value"]);
});

test("a Sub Task without a schema and an older payload mapping get the properties too", () => {
  const plain = task("Child", "subtask", step("Start", "start"), step("End", "end"));
  for (const [target, mappings, expected] of [[plain, {}, "payload"], [child, { "payload.order": "1" }, "payload.order"]]) {
    const main = caller(mappings);
    const found = keys(editor.resolvedActivityContract ? editor.resolvedActivityContract(main.activities[1], main, [main, target], []).input
      : editor.mappingImpactFields(main.activities[1], main, [main, target], [], []).input.map(row => ({ key: row.path })));
    assert.ok(found.includes(expected) && found.includes("$properties"), found.join());
  }
});

test("properties neither hide nor cause a missing required input", () => {
  const issues = mappings => { const main = caller(mappings); return editor.activityMappingIssues(main.activities[1], main, [main, child], [], [], true).map(issue => issue.path); };
  assert.deepEqual(issues({ "$properties.0": "{}", "$properties.0.name": "a", "$properties.0.value": "1" }), ["order"]);
  assert.deepEqual(issues({ order: "1", "$properties.0": "{}" }), []);
  assert.deepEqual(issues({ payload: "${last}", "$properties.0.name": "a" }), []);
});

test("Start never reports a missing input: the caller supplies it", () => {
  assert.deepEqual(editor.activityMappingIssues(child.activities[0], child, [child], [], []), []);
  const generated = task("G", "subtask", step("Start", "start", { mapRootDirectly: true, outputSchema: { type: "object", required: ["a"], properties: { a: { type: "string" } } } }));
  assert.deepEqual(editor.activityMappingIssues(generated.activities[0], generated, [generated], [], []), []);
});

test("names that callers send are offered inside the Sub Task", () => {
  const main = caller({ "$properties.0.name": "orderId", "$properties.1.name": '"region code"', "$properties.2.name": "${last.key}", "$properties.3.name": "concat('a','b')",
    "$properties.4.name": "'quoted'", "$properties.5.value": "1", name: "other" });
  const byName = { ...main, id: "M2", activities: [step("C", "call_task", { taskId: "", dynamicTaskId: "Child", inputMappings: { "$properties.0.name": "batch" } })] };
  const other = { ...main, id: "M3", activities: [step("C", "call_task", { taskId: "Else", inputMappings: { "$properties.0.name": "no" } })] };
  assert.deepEqual(props.receivedPropertyNames(child, [main, byName, other, child]), ["batch", "orderId", "quoted", "region code"]);
  assert.deepEqual(props.receivedPropertyNames(undefined, [main]), []);
  const sources = editor.upstreamActivitySources(child.activities[1], child, [main, child]);
  const paths = editor.mappingCompletionPaths(sources);
  assert.ok(paths.includes("context.properties") && paths.includes("context.properties.orderId"));
  const open = task("Child", "subtask", step("Start", "start"), step("Work", "log"));
  assert.ok(editor.mappingCompletionPaths(editor.upstreamActivitySources(open.activities[1], open, [main, open])).includes("context.properties.orderId"));
});

test("property rows are found in order and other paths are not", () => {
  assert.deepEqual(props.callPropertyRows({ "$properties.10.name": "", "$properties.2": "{}", "$properties": "x", "x.$properties.4": 1, "$propertiesx.3": 1 }), [2, 10]);
  assert.deepEqual(props.callPropertyRows(undefined), []);
  assert.deepEqual(["$properties", "$properties.0", "$properties.0.name", "$propertiesx", "a.$properties"].map(props.isCallPropertyPath), [true, true, true, false, false]);
  assert.deepEqual(["$properties", "$properties.12", "$properties.0.name"].map(props.isCallPropertyRow), [false, true, false]);
});

test("Start lists only mappings that change its input", () => {
  assert.deepEqual(props.startOverrides({ inputMappings: { payload: "${input}" } }), []);
  assert.deepEqual(props.startOverrides({ inputMappings: { a: "${input.a}", $occurrences: [], b: "" } }), []);
  assert.deepEqual(props.startOverrides({ inputMappings: { payload: "${input.request}", c: { $rule: "if", source: "${input.d}" } } }), [["payload", "${input.request}"], ["c", "${input.d}"]]);
  assert.deepEqual(props.startOverrides(undefined), []);
});

test("Start has no Input tab and Run and Debug send the properties", async () => {
  const main = await read("main.tsx");
  assert.match(main, /const hideActivityInput = node\?\.type === "start"/);
  assert.equal(main.match(/\{task_properties: launch\.taskProperties\}/g).length, 2);
  assert.match(await read("ExecutionSetupDialog.tsx"), /Properties from the caller \(JSON, optional\)/);
});

test("the next run remembers the properties of a Sub Task", async () => {
  const { rememberLaunchInputs } = await load("launchInputs.ts");
  const used = { a: { payload: "{}", properties: '{"k":1}' }, b: { payload: "{}" } };
  const launches = [{ mode: "subtask", taskId: "a", options: { input: { x: 1 } } }, { mode: "debug", taskId: "b", options: {} }];
  const saved = rememberLaunchInputs({}, used, launches);
  assert.equal(saved.a.properties, '{"k":1}');
  assert.ok(!("properties" in saved.b));
  assert.equal(rememberLaunchInputs({}, used, [{ mode: "debug", taskId: "a", options: {} }]).a.properties, '{"k":1}');
  assert.equal(rememberLaunchInputs({}, { a: { properties: "{}" } }, [{ mode: "debug", taskId: "a", options: {} }]).a.properties, "{}");
});

test("Function Reference is in the Help menu and finds functions by any part of the name", async () => {
  const main = await read("main.tsx");
  assert.match(main, /Function Reference/);
  const dialog = await read("FunctionReferenceDialog.tsx");
  assert.match(dialog, /showModal\(\);\n\s*searchBox\.current\?\.focus\(\)/, "typing must reach the search box as soon as the window opens");
  const { searchFunctions } = await load("functionTrialInputs.ts");
  const entries = ["concat", "compare", "string-join", "normalize-space"].map(name => ({ key: name, name, category: "Strings", description: `About ${name}` }));
  const rank = (name, token) => name.toLowerCase().includes(token) ? name.toLowerCase().startsWith(token) ? 0 : 1 : -1;
  assert.equal(searchFunctions(entries, "", rank).length, 4);
  assert.ok(searchFunctions(entries, "JOIN", rank).some(entry => entry.name === "string-join"));
  assert.equal(searchFunctions(entries, "zzz", rank).length, 0);
});

test("numbers typed for a test run keep their value", async () => {
  const { parseInputJson, readSubtaskInput, newSubtaskInputDraft } = await load("subtaskInput.ts");
  const field = (type, path = "n") => ({ key: path, path: [path], label: path, type, required: false, example: 1 });
  const typed = (type, text) => readSubtaskInput({ ...newSubtaskInputDraft(), method: "form", values: { n: text } }, [field(type)]).n;
  for (const [text, expected] of [[".5", 0.5], ["5.", 5], ["+5", 5], ["007", 7], ["-0.10", -0.1], ["1e3", 1000]]) assert.equal(JSON.stringify(typed("number", text)), JSON.stringify(typed("number", String(expected))), text);
  for (const text of ["", ".", "e5", "1,5", "abc", "1e999", "--1"]) assert.throws(() => typed("number", text), Error, text);
  assert.equal(JSON.stringify(parseInputJson('{"id":12345678901234567890}')), '{"id":12345678901234567890}');
  assert.equal(typed("string|null", "null"), null);
  assert.equal(typed("string|null", "hello"), "hello");
  assert.equal(typed("string|null", '"null"'), "null");
});

test("unit test values refuse a number that would change", async () => {
  const { parseTestJson } = await load("MypyUnitValueEditor.tsx");
  assert.deepEqual(parseTestJson('{"a":[1,2.5,9007199254740991]}'), { a: [1, 2.5, 9007199254740991] });
  for (const text of ["9007199254740993", "1e999", '{"a":123456789012345678901}']) assert.throws(() => parseTestJson(text), /quotes/, text);
});

test("an unknown security operation has no defaults, whatever its name", async () => {
  const { securityActivityDefaults } = await load("securityActivities.ts");
  for (const name of ["constructor", "toString", "__proto__", "missing"]) assert.deepEqual({ ...securityActivityDefaults(name) }, {}, name);
});
