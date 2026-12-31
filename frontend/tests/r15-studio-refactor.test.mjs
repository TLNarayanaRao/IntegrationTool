// Round 15 · Studio design time: content search, find usages for task variables,
// and Rename and Update References (environment properties and task variables).
// backend/tests/test_r15_studio_refactor.py runs every sample rename below in the
// Studio runtime and proves the renamed project behaves exactly like the original.
import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";
import { linkPropertyNames } from "./property-names-source.mjs";

const load = async path => {
  const source = await readFile(new URL(path, import.meta.url), "utf8");
  const code = ts.transpileModule(linkPropertyNames(source), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
};
const r = await load("../src/studioRefactor.ts");
const sample = async name => JSON.parse(await readFile(new URL(`../public/samples/${name}.json`, import.meta.url), "utf8"));
const FIXTURE = new URL("../../backend/tests/fixtures/r15_studio_refactor_cases.json", import.meta.url);

const fixture = () => ({
  id: "p", name: "P", active_environment: "local",
  tasks: [
    { id: "main", name: "Orders", kind: "starter", package_path: "Inbound", task_variables: [{ name: "total", value: 0 }, { name: "totalTax", value: 0 }],
      activities: [
        { id: "Publish", name: "Publish", type: "kafka", config: { resourceId: "bus", topic: "${properties.orders.topic}",
          inputMappings: { body: "concat(${properties.orders.topic}, ${vars.total})", note: "${properties.orders.topicX}",
            $occurrences: [{ target: "lines.id", occurrenceId: "o1", source: "${vars.total.amount}" }] },
          headers: { "x-key": "${properties.limits.max}" }, constantValue: "__mina_constant__:\"${properties.orders.topic}\"",
          password: "${properties.orders.topic}", templateHistory: ["${properties.orders.topic}"] } },
        { id: "Assign", name: "Assign", type: "basic", config: { operation: "assign", variable: "total", inputMappings: { value: "${vars.totalTax}" } } },
        { id: "Assign2", name: "Assign2", type: "basic", config: { operation: "assign", inputMappings: { variable: "\"total\"", value: "1" } } },
        { id: "Get", name: "Get", type: "basic", config: { operation: "get_process_variable", variable: "totalTax", outputName: "copy" } },
        { id: "Map", name: "Map", type: "mapper", config: { mappings: [{ target: "out.t", source: "${vars.total}" }, { target: "out.c", constant: "${vars.total}" }] } },
      ],
      groups: [{ id: "g1", name: "Gate", type: "if", config: { condition: "${vars.total} > 1", indexVariable: "i", currentElementName: "item", accumulatorVariable: "acc" } }],
      transitions: [{ id: "t1", source: "Publish", target: "Assign", condition: "${properties.orders.topic} = 'a' and ${vars.total} > 0" }] },
    { id: "other", name: "Other", kind: "subtask", task_variables: [{ name: "total", value: 1 }],
      activities: [{ id: "End", name: "End", type: "end", config: { inputMappings: { result: "${vars.total}" } } }], transitions: [] },
    { id: "lib", name: "Library", kind: "subtask", library_origin: { alias: "ops", public: true },
      activities: [{ id: "Hidden", name: "Hidden", type: "basic", config: { value: "${properties.shared.key}" } }], transitions: [] },
  ],
  resources: [{ id: "bus", name: "Bus", type: "kafka", config: { bootstrap: "${connections.kafka.host}", password: "secret-value" } }],
  schemas: [{ id: "fmt", name: "Orders.json", content: '{"dataFormat":{"delimiter":"${properties.orders.topic}"}}' }],
  properties: {
    local: [{ key: "orders.topic", value: "orders" }, { key: "orders.topicX", value: "x" }, { key: "limits", value: { max: 5 }, data_type: "json" },
      { key: "connections.kafka.host", value: "localhost:9092" }, { key: "shared.key", value: "s" }, { key: "db.password", value: "pw", data_type: "password" },
      { key: "alias", value: "${properties.orders.topic}" }],
    qa: [{ key: "orders.topic", value: "qa-orders" }],
    production: [{ key: "orders.topic", value: "prod-orders" }],
  },
  custom_functions: [{ name: "topic", parameters: [], expression: "upper(${properties.orders.topic})" }],
});

test("content search finds text inside mappings, conditions and values with exact Input field locations", () => {
  const project = fixture();
  const { rows, total } = r.searchProjectContent(project, "VARS.TOTAL.amount");
  assert.equal(total, 1);
  assert.deepEqual(rows[0].location, { kind: "inputMapping", taskId: "main", activityId: "Publish", field: { path: "lines.id", occurrenceId: "o1" } });
  assert.match(rows[0].snippet, /vars\.total\.amount/);
  const mapper = r.searchProjectContent(project, "${vars.total}").rows.find(row => row.name === "Map");
  assert.deepEqual(mapper.location, { kind: "inputMapping", taskId: "main", activityId: "Map", field: { path: "out.t", occurrenceId: undefined } });
  const transition = r.searchProjectContent(project, "= 'a'").rows;
  assert.deepEqual(transition.map(row => row.location), [{ kind: "transition", taskId: "main", id: "t1" }]);
  assert.equal(r.searchProjectContent(project, "qa-orders").rows[0].location.environment, "qa");
  // Secrets, password properties, production, constants, history and installed library internals are never searched.
  for (const hidden of ["secret-value", "pw", "prod-orders", "shared.key"]) assert.equal(r.searchProjectContent(project, hidden).total, 0, hidden);
  assert.equal(r.searchProjectContent(project, "Orders.json").total, 0);
  assert.equal(r.searchProjectContent(project, "delimiter").rows[0].kind, "Schema");
  assert.equal(r.searchProjectContent(project, "VARS.TOTAL.amount", { matchCase: true }).total, 0);
  assert.equal(r.searchProjectContent(project, "a").total, 0, "one character does not search");
  const limited = r.searchProjectContent(project, "orders", { limit: 2 });
  assert.equal(limited.rows.length, 2);
  assert.ok(limited.total > 2);
});

test("variable rows and find usages cover reads, writes, literal bindings, groups and transitions", () => {
  const project = fixture();
  const rows = r.variableSearchRows(project);
  assert.deepEqual(rows.map(row => `${row.target.taskId}:${row.name}`), ["main:total", "main:totalTax", "other:total"]);
  const usages = r.variableUsages(project, { kind: "variable", taskId: "main", id: "total" });
  assert.deepEqual(usages.map(row => row.name), ["Publish", "Assign", "Assign2", "Map", "Gate", "Publish → Assign"]);
  assert.match(usages.find(row => row.name === "Assign").detail, /variable/);
  assert.deepEqual(usages[0].location, { kind: "inputMapping", taskId: "main", activityId: "Publish", field: { path: "body", occurrenceId: undefined } });
  assert.deepEqual(r.variableUsages(project, { kind: "variable", taskId: "main", id: "totalTax" }).map(row => row.name), ["Assign", "Get"]);
});

test("property rename rewrites every environment and reference precisely", () => {
  const project = fixture();
  const before = JSON.stringify(project);
  const plan = r.planPropertyRename(project, "orders.topic", "orders.queue");
  assert.equal(plan.error, "");
  assert.equal(JSON.stringify(project), before, "planning never mutates the project");
  const next = plan.project;
  const publish = next.tasks[0].activities[0].config;
  assert.equal(publish.topic, "${properties.orders.queue}");
  assert.equal(publish.inputMappings.body, "concat(${properties.orders.queue}, ${vars.total})");
  assert.equal(publish.inputMappings.note, "${properties.orders.topicX}", "a longer key with the same prefix is untouched");
  assert.equal(publish.constantValue, project.tasks[0].activities[0].config.constantValue, "constants are literal text");
  assert.deepEqual(publish.templateHistory, ["${properties.orders.topic}"], "history is data");
  assert.equal(next.tasks[0].transitions[0].condition, "${properties.orders.queue} = 'a' and ${vars.total} > 0");
  assert.equal(next.schemas[0].content, '{"dataFormat":{"delimiter":"${properties.orders.queue}"}}');
  assert.equal(next.custom_functions[0].expression, "upper(${properties.orders.queue})");
  for (const environment of ["local", "qa", "production"]) {
    assert.ok(next.properties[environment].some(item => item.key === "orders.queue"), environment);
    assert.ok(!next.properties[environment].some(item => item.key === "orders.topic"), environment);
  }
  assert.equal(next.properties.local.find(item => item.key === "alias").value, "${properties.orders.queue}");
  assert.equal(next.tasks[1], project.tasks[1], "untouched tasks keep their identity");
  assert.ok(plan.changes.some(change => change.where === "Inbound/Orders / Publish" && change.field === "inputMappings.body"));
  // Renaming back restores the original project exactly.
  assert.deepEqual(r.planPropertyRename(next, "orders.queue", "orders.topic").project, project);
});

test("property rename follows JSON paths, ${connections.*} and getMinaProperty", () => {
  const project = fixture();
  project.tasks[0].activities.push({ id: "X", name: "X", type: "xml", config: { expression: "project:getMinaProperty('limits')" } });
  const plan = r.planPropertyRename(project, "limits", "quotas");
  assert.equal(plan.error, "");
  assert.equal(plan.project.tasks[0].activities[0].config.headers["x-key"], "${properties.quotas.max}");
  assert.equal(plan.project.tasks[0].activities[5].config.expression, "project:getMinaProperty('quotas')");
  const host = r.planPropertyRename(project, "connections.kafka.host", "connections.kafka.server");
  assert.equal(host.project.resources[0].config.bootstrap, "${connections.kafka.server}");
  assert.match(r.planPropertyRename(project, "connections.kafka.host", "kafka.server").error, /connections\./);
});

test("property rename refuses collisions, overlaps, library references and program text", () => {
  const project = fixture();
  assert.match(r.planPropertyRename(project, "orders.topic", "orders.topicX").error, /already exists/);
  assert.match(r.planPropertyRename(project, "orders.topic", "limits.max").error, /overlap/);
  assert.match(r.planPropertyRename(project, "orders.topic", "orders").error, /overlap/);
  assert.match(r.planPropertyRename(project, "orders.topic", "bad name").error, /letters/);
  assert.match(r.planPropertyRename(project, "orders.topic", "a..b").error, /letters/);
  assert.match(r.planPropertyRename(project, "missing", "x").error, /does not exist/);
  assert.match(r.planPropertyRename(project, "shared.key", "shared.value").error, /installed library task/);
  const scripted = fixture();
  scripted.tasks[0].activities.push({ id: "S", name: "Script", type: "script_transform", config: { script: "x = ${properties.orders.topic}\n---\nx" } });
  const plan = r.planPropertyRename(scripted, "orders.topic", "orders.queue");
  assert.equal(plan.project, null);
  assert.match(plan.error, /Script · script/);
  const bare = fixture();
  bare.tasks[0].activities[0].config.xpath = "$properties/orders.topic";
  assert.match(r.planPropertyRename(bare, "orders.topic", "orders.queue").error, /Publish · xpath/);
  const noted = fixture();
  noted.tasks[0].activities[0].config.description = "Uses properties.orders.topic";
  const warned = r.planPropertyRename(noted, "orders.topic", "orders.queue");
  assert.equal(warned.error, "");
  assert.match(warned.warnings.join(), /description/);
});

test("variable rename rewrites declarations, reads, writes and literal bindings in one task only", () => {
  const project = fixture();
  const target = { kind: "variable", taskId: "main", id: "total" };
  const plan = r.planVariableRename(project, target, "grandTotal");
  assert.equal(plan.error, "");
  const task = plan.project.tasks[0];
  assert.deepEqual(task.task_variables.map(item => item.name), ["grandTotal", "totalTax"]);
  assert.equal(task.activities[0].config.inputMappings.body, "concat(${properties.orders.topic}, ${vars.grandTotal})");
  assert.equal(task.activities[0].config.inputMappings.$occurrences[0].source, "${vars.grandTotal.amount}");
  assert.equal(task.activities[1].config.variable, "grandTotal");
  assert.equal(task.activities[1].config.inputMappings.value, "${vars.totalTax}", "a longer name with the same prefix is untouched");
  assert.equal(task.activities[2].config.inputMappings.variable, "\"grandTotal\"");
  assert.equal(task.activities[3].config.variable, "totalTax");
  assert.equal(task.activities[4].config.mappings[1].constant, "${vars.total}", "constants are literal text");
  assert.equal(task.groups[0].config.condition, "${vars.grandTotal} > 1");
  assert.equal(task.transitions[0].condition, "${properties.orders.topic} = 'a' and ${vars.grandTotal} > 0");
  assert.equal(plan.project.tasks[1], project.tasks[1], "another task's variable of the same name is untouched");
  assert.equal(plan.changes[0].field, "name");
  assert.deepEqual(r.planVariableRename(plan.project, { ...target, id: "grandTotal" }, "total").project, project);
  // The legacy `process` copy of a task is cleared (Studio rebuilds it), never left stale or reported.
  const legacy = { ...fixture(), process: { activities: [{ config: { a: "${vars.total}" } }] } };
  const cleared = r.planVariableRename(legacy, target, "grandTotal");
  assert.equal(cleared.project.process, undefined);
  assert.deepEqual(cleared.warnings, []);
  assert.equal(r.planPropertyRename(legacy, "orders.topic", "orders.queue").project.process, undefined);
});

test("variable rename refuses collisions, shadowing group variables, dynamic names and invalid names", () => {
  const project = fixture();
  const target = { kind: "variable", taskId: "main", id: "total" };
  assert.match(r.planVariableRename(project, target, "totalTax").error, /already exists/);
  assert.match(r.planVariableRename(project, target, "copy").error, /already used/);
  const loop = fixture();
  Object.assign(loop.tasks[0].groups[0], { type: "for_each", config: { ...loop.tasks[0].groups[0].config, accumulateOutput: true } });
  for (const name of ["acc", "i", "item", "currentElement", "currentIndex"]) assert.match(r.planVariableRename(loop, target, name).error, /loop/, name);
  // An if block sets none of these for its members, whatever is left in its configuration.
  assert.equal(r.planVariableRename(project, target, "acc").error, "");
  assert.match(r.planVariableRename(project, target, "2x").error, /letter/);
  assert.match(r.planVariableRename(project, { ...target, taskId: "lib" }, "x").error, /cannot be changed/);
  const dynamic = fixture();
  dynamic.tasks[0].activities[2].config.inputMappings.variable = "concat('to', 'tal')";
  assert.match(r.planVariableRename(dynamic, target, "grandTotal").error, /calculated at run time/);
  const xpath = fixture();
  xpath.tasks[0].transitions[0].bw_xpath = { variables: { total: "vars.total" } };
  assert.match(r.planVariableRename(xpath, target, "grandTotal").error, /imported XPath/);
  const shadow = fixture();
  Object.assign(shadow.tasks[0].groups[0], { type: "for_each", config: { ...shadow.tasks[0].groups[0].config, indexVariable: "total" } });
  assert.match(r.planVariableRename(shadow, target, "grandTotal").error, /loop/);
});

// ------------------------------------------------------------------ sample projects

const SAMPLE_CASES = [
  ["data-format-parsing-workbench", { kind: "property", from: "workbench.folder", to: "workbench.inbox" }],
  ["data-format-parsing-workbench", { kind: "variable", taskId: "Parse-Typed-Orders", from: "ordersCsv", to: "orderLines" }],
  ["group-operations", { kind: "variable", taskId: "For-Each", from: "result", to: "captured" }],
  ["group-operations", { kind: "variable", taskId: "For-Each", from: "lineValue", to: "lineText" }],
  ["edi-partner-document-intake", { kind: "variable", taskId: "Reject-One-Order", from: "rejectedOrders", to: "declinedOrders" }],
  ["high-volume-patterns", { kind: "property", from: "patterns.stateFile", to: "patterns.stateStore" }],
  ["high-volume-patterns", { kind: "variable", taskId: "Resequence-Order-Events", from: "orderKey", to: "sequenceKey" }],
  ["variable-scopes", { kind: "variable", taskId: "job-north", from: "demoCode", to: "regionCode" }],
  ["mapping-assistant-patterns", { kind: "variable", taskId: "Run-Sample", from: "orderFeed", to: "orderStream" }],
  ["router-main-template", { kind: "property", from: "advanced.retryCount", to: "advanced.retryAttempts" }],
];

const plan = (project, rename) => rename.kind === "property" ? r.planPropertyRename(project, rename.from, rename.to)
  : r.planVariableRename(project, { kind: "variable", taskId: rename.taskId, id: rename.from }, rename.to);

// A rename only ever changes string values: same keys, same array lengths.
function leafPatch(before, after, path = [], out = []) {
  if (typeof before === "string" || typeof after === "string") {
    if (before !== after) out.push([path, before, after]);
    return out;
  }
  if (Array.isArray(before)) {
    assert.ok(Array.isArray(after) && after.length === before.length, `array changed at ${path.join("/")}`);
    before.forEach((item, index) => leafPatch(item, after[index], [...path, index], out));
    return out;
  }
  if (before && typeof before === "object") {
    assert.deepEqual(Object.keys(after), Object.keys(before), `keys changed at ${path.join("/")}`);
    for (const key of Object.keys(before)) leafPatch(before[key], after[key], [...path, key], out);
    return out;
  }
  assert.deepEqual(after, before, `value changed at ${path.join("/")}`);
  return out;
}

test("sample renames change only references, round-trip exactly and match the runtime equivalence fixture", async () => {
  const cases = [];
  for (const [name, rename] of SAMPLE_CASES) {
    const project = await sample(name);
    const result = plan(project, rename);
    assert.equal(result.error, "", `${name} ${rename.from}`);
    // A legacy `process` copy of a task is dropped, as after any Studio task edit.
    const dropProcess = project.process != null;
    if (dropProcess) {
      assert.ok("process" in result.project && result.project.process === undefined);
      delete project.process;
      delete result.project.process;
    }
    const patch = leafPatch(project, result.project);
    assert.ok(patch.length >= 2, `${name} ${rename.from} renames the declaration and at least one reference`);
    assert.equal(patch.length, result.changes.length, `${name}: every change is previewed`);
    for (const [, before, after] of patch) assert.ok(before.includes(rename.from) && after.includes(rename.to), `${name}: ${before} -> ${after}`);
    const back = plan(result.project, { ...rename, from: rename.to, to: rename.from });
    assert.deepEqual(back.project, project, `${name}: renaming back restores the sample`);
    cases.push({ sample: name, rename, ...(dropProcess ? { drop_process: true } : {}), patch });
  }
  const text = JSON.stringify(cases, null, 1) + "\n";
  if (process.env.R15_UPDATE_FIXTURE === "1") await writeFile(FIXTURE, text);
  assert.equal(await readFile(FIXTURE, "utf8"), text, "Run with R15_UPDATE_FIXTURE=1 after changing studioRefactor.ts, then run test_r15_studio_refactor.py");
});

test("search dialog wiring: lazy chunk, modal layer, labelled controls and one undoable change", async () => {
  const dialog = await readFile(new URL("../src/ProjectSearchDialog.tsx", import.meta.url), "utf8");
  const panel = await readFile(new URL("../src/RefactorRenamePanel.tsx", import.meta.url), "utf8");
  const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(main, /const ProjectSearch = deferredDialog\(\(\) => import\("\.\/ProjectSearchDialog"\)\)/);
  assert.doesNotMatch(main, /from "\.\/studioRefactor"|from "\.\/RefactorRenamePanel"/, "refactoring code stays in the dialog chunk");
  assert.match(main, /onRefactor=\{executionActive \? undefined : \(apply, summary\) => \{ setProject\(current => apply\(current\)\)/);
  assert.match(main, /label: "Search in Contents"/);
  assert.match(dialog, /<ModalLayer>/);
  assert.match(dialog, /aria-label="Search in"/);
  assert.match(dialog, /aria-label=\{`Rename \$\{row\.name\} and update references`\}/);
  assert.match(panel, /Re-plan against the latest project/);
  assert.match(panel, /disabled=\{!ready\}/);
  const css = await readFile(new URL("../src/studio-refactor.css", import.meta.url), "utf8");
  assert.match(css, /max-height: min\(22rem, 45dvh\)/);
  assert.doesNotMatch(css, /#[0-9a-f]{3,6}(?![^(]*\))/i, "colours come from theme variables (fallbacks only)");
});
