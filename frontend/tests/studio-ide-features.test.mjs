import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";
import { linkPropertyNames } from "./property-names-source.mjs";
import { entrySource } from "./starter-source.mjs";

const compile = source => ts.transpileModule(linkPropertyNames(source), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const moduleUrl = source => `data:text/javascript;base64,${Buffer.from(compile(source)).toString("base64")}`;
const read = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");
const load = async (name, replacements = {}) => {
  let source = await read(name);
  for (const [from, to] of Object.entries(replacements)) source = source.replaceAll(`"${from}"`, JSON.stringify(to));
  return import(moduleUrl(source));
};
const memoryStorage = () => {
  const values = new Map();
  return { values, getItem: key => values.has(key) ? values.get(key) : null, setItem: (key, value) => values.set(key, String(value)), removeItem: key => values.delete(key) };
};

const profiles = await load("debugProfileStore.ts");
const comparison = await load("runComparison.ts");
const replace = await load("projectReplace.ts");
const versions = await load("projectVersions.ts");
const snippets = await load("activitySnippets.ts");
const assertions = await load("mypyUnitAssertions.ts");
const studioObjectName = moduleUrl(await read("studioObjectName.ts"));
const mapperLoopMappings = moduleUrl(await read("mapperLoopMappings.ts"));
const lookupReferences = moduleUrl(await read("lookupReferences.ts"));
const sharedVariableResources = moduleUrl(await read("sharedVariableResources.ts"));
const projectSearch = moduleUrl((await read("projectSearch.ts"))
  .replace('"./lookupReferences"', JSON.stringify(lookupReferences)).replace('"./sharedVariableResources"', JSON.stringify(sharedVariableResources)).replace('"./studioObjectName"', JSON.stringify(studioObjectName))
  .replace('"./mapperLoopMappings"', JSON.stringify(mapperLoopMappings)));
const unused = await load("unusedItems.ts", { "./projectSearch": projectSearch, "./studioObjectName": studioObjectName });

test("debug profiles persist per project and drop malformed or stale entries", () => {
  const storage = memoryStorage();
  const rule = { task_id: "t", activity_id: "a", phase: "after", mode: "log", condition: "${last.x} > 1", every: 2, log_expression: "${last.x}" };
  profiles.saveDebugProfile("p1", { rules: [rule], watches: ["${last}"], pauseOnError: false, pauseErrorTypes: ["Timeout"] }, storage);
  assert.deepEqual(profiles.loadDebugProfile("p1", storage), { rules: [rule], watches: ["${last}"], pauseOnError: false, pauseErrorTypes: ["Timeout"] });
  assert.deepEqual(profiles.loadDebugProfile("p2", storage), profiles.defaultDebugProfile());
  storage.setItem("mina.debugProfile.v1:p3", JSON.stringify({ rules: [{ task_id: "t" }, { ...rule, every: -4, phase: "x" }], watches: [5, " "], pauseOnError: "no" }));
  const cleaned = profiles.loadDebugProfile("p3", storage);
  assert.deepEqual(cleaned.rules, [{ ...rule, every: 1, phase: "before" }]);
  assert.deepEqual(cleaned.watches, []);
  assert.equal(cleaned.pauseOnError, true);
  storage.setItem("mina.debugProfile.v1:bad", "{not json");
  assert.deepEqual(profiles.loadDebugProfile("bad", storage), profiles.defaultDebugProfile());
  profiles.saveDebugProfile("p1", profiles.defaultDebugProfile(), storage);
  assert.equal(storage.getItem("mina.debugProfile.v1:p1"), null, "default settings remove the stored entry");
  assert.deepEqual(profiles.liveRules([rule, { ...rule, activity_id: "gone" }], [{ id: "t", activities: [{ id: "a" }] }]), [rule]);
  assert.deepEqual(profiles.parseErrorTypes(" Timeout, timeout\nHTTP_ERROR,, "), ["Timeout", "HTTP_ERROR"]);
});

test("run comparison aggregates activity outcomes, durations and output differences", () => {
  const event = (activityId, outcome, durationMs) => ({ kind: "activity", taskId: "t", taskName: "Orders", activityId, activityName: activityId, outcome, durationMs });
  const key = id => JSON.stringify(["t", id]);
  const left = { id: "1", taskName: "Orders", status: "completed", startedAt: "1", path: [event("a", "completed", 5), event("b", "failed", 2), event("b", "completed", 3), { kind: "transition", taskId: "t" }],
    outputs: { activities: { [key("a")]: { output: { total: 1, items: [1, 2] } }, [key("b")]: { output: "x" } }, omitted: 0 } };
  const right = { id: "2", taskName: "Orders", status: "completed", startedAt: "2", path: [event("a", "completed", 7), event("b", "completed", 1), event("c", "mocked", 0)],
    outputs: { activities: { [key("a")]: { output: { total: 2, items: [1] } }, [key("b")]: { output: "x" } }, omitted: 0 } };
  const rows = Object.fromEntries(comparison.compareExecutions(left, right).map(row => [row.activityId, row]));
  assert.deepEqual(rows.a.left, { outcome: "completed", count: 1, durationMs: 5 });
  assert.equal(rows.a.durationDeltaMs, 2);
  assert.equal(rows.a.output, "different");
  assert.deepEqual(rows.a.changedPaths, ["/items/1", "/total"]);
  assert.deepEqual(rows.b.left, { outcome: "completed", count: 2, durationMs: 5 });
  assert.equal(rows.b.output, "same");
  assert.equal(comparison.rowDiffers(rows.b), true, "invocation count changed");
  assert.equal(rows.c.left, undefined);
  assert.equal(rows.c.output, "unavailable");
  const withoutOutputs = comparison.compareExecutions({ ...left, outputs: undefined }, right);
  assert.ok(withoutOutputs.every(row => row.output === "unavailable"));
  assert.deepEqual(comparison.changedPaths({ "a/b": 1 }, { "a/b": 2 }), ["/a~1b"]);
});

test("find and replace previews matches, honours the selection and never touches secrets", () => {
  const project = {
    tasks: [{ id: "t", name: "Orders", activities: [
      { id: "a", name: "Call", config: { url: "https://old.example.com/orders", password: "old-secret", inputMappings: { body: { expression: "${last.old}", constant: "old" } },
        note: "__mina_constant__:old", sampleData: "old" } },
      { id: "b", name: "Log", config: { message: "Folder OLD and oldest" } },
    ], transitions: [{ id: "e", source: "a", target: "b", condition: "${last.status} == 'old'" }], groups: [] },
    { id: "lib", name: "Lib", library_origin: { alias: "x" }, activities: [{ id: "c", name: "C", config: { url: "old" } }], transitions: [] }],
    resources: [{ id: "r", name: "HTTP", config: { host: "old.example.com", apiKey: "old" } }],
    properties: { local: [{ key: "base", value: "old" }, { key: "dbPassword", value: "old" }, { key: "pw", value: "old", data_type: "password" }],
      production: [{ key: "base", value: "old" }] },
  };
  const plan = replace.planReplace(project, "old", "new");
  const fields = plan.matches.map(match => `${match.name}:${match.field}`);
  assert.deepEqual(fields.sort(), ["Call → Log:condition", "Call:inputMappings.body.expression", "Call:url", "HTTP:host", "Log:message", "base:value"].sort());
  assert.equal(plan.total, 8, "Folder, OLD and oldest all contain old");
  assert.equal(plan.project.tasks[0].activities[0].config.url, "https://new.example.com/orders");
  assert.equal(plan.project.tasks[0].activities[0].config.password, "old-secret");
  assert.equal(plan.project.tasks[0].activities[0].config.inputMappings.body.constant, "old");
  assert.equal(plan.project.tasks[0].activities[0].config.note, "__mina_constant__:old");
  assert.equal(plan.project.tasks[1], project.tasks[1], "library task untouched");
  assert.equal(plan.project.properties.production, project.properties.production);
  assert.equal(plan.project.properties.local[1].value, "old");
  assert.equal(plan.project.tasks[0].activities[1].config.message, "Fnewer new and newest");
  const whole = replace.planReplace(project, "old", "$&-x", { matchCase: true, wholeWord: true });
  assert.equal(whole.project.tasks[0].activities[1].config.message, "Folder OLD and oldest");
  assert.equal(whole.project.tasks[0].activities[0].config.url, "https://$&-x.example.com/orders", "replacement text is literal");
  const only = replace.planReplace(project, "old", "new", {}, new Set([plan.matches.find(match => match.name === "HTTP").key]));
  assert.equal(only.replaced, 1);
  assert.equal(only.project.resources[0].config.host, "new.example.com");
  assert.equal(only.project.tasks, project.tasks.map((item, index) => only.project.tasks[index]) && only.project.tasks);
  assert.equal(only.project.tasks[0], project.tasks[0], "unselected matches are not changed");
  assert.equal(replace.planReplace(project, "absent", "x").project, project);
});

test("replace covers tracked fields, as search and rename do", () => {
  const project = { tasks: [{ id: "t", name: "T", activities: [], transitions: [], tracked_fields: [{ name: "old", expression: "${input.old.id}", mask: true }, { name: "other", expression: "${input.id}" }] }], resources: [], properties: {} };
  const plan = replace.planReplace(project, "old", "new");
  assert.deepEqual(plan.matches.map(match => [match.kind, match.name, match.field]), [["Tracked field", "old", "expression"]]);
  assert.deepEqual(plan.project.tasks[0].tracked_fields, [{ name: "old", expression: "${input.new.id}", mask: true }, { name: "other", expression: "${input.id}" }]);
  assert.equal(replace.planReplace(project, "absent", "x").project, project);
});

test("values typed in Debug tools and the Transform test keep the digits of long numbers", async () => {
  const debug = await readFile(new URL("../src/DebugToolsDialog.tsx", import.meta.url), "utf8"), panels = await readFile(new URL("../src/ActivityPanels.tsx", import.meta.url), "utf8");
  assert.match(debug, /value = parseInputJson\(editValue\)/);
  assert.match(debug, /testInput : parseInputJson\(testInput\), fields/);
  assert.match(panels, /parseInputJson\(input\) : input/);
  assert.match(panels, /attributes: parseInputJson\(attributes \|\| "\{\}"\), variables: parseInputJson/);
});

test("replace never breaks the selected connection, schema, task or operation", () => {
  const config = { operation: "publish", resourceId: "orders-kafka", schemaId: "orders-xsd", taskId: "${properties.orders.task}", topic: "orders",
    inputMappings: { $occurrences: [{ target: "id", occurrenceId: "orders-1", expression: "${input.orders}" }] } };
  const project = { tasks: [{ id: "t", name: "T", activities: [{ id: "a", name: "Send", config }], transitions: [] }], resources: [], properties: {} };
  const next = replace.planReplace(project, "orders", "sales").project.tasks[0].activities[0].config;
  assert.deepEqual([next.resourceId, next.schemaId, next.taskId, next.topic], ["orders-kafka", "orders-xsd", "${properties.sales.task}", "sales"]);
  assert.deepEqual(next.inputMappings.$occurrences[0], { target: "id", occurrenceId: "orders-1", expression: "${input.sales}" });
  assert.equal(replace.planReplace(project, "publish", "send").project, project);
});

test("version diff lists task, activity, connection and property changes and a line diff", () => {
  const base = { name: "P", active_task_id: "t", tasks: [{ id: "t", name: "Orders", activities: [{ id: "a", name: "A", config: { x: 1 } }, { id: "b", name: "B", config: {} }], transitions: [] }],
    resources: [{ id: "r", name: "HTTP", config: {} }], schemas: [], properties: { local: [{ key: "k", value: "1" }, { key: "pw", value: "enc1", data_type: "password" }] } };
  const current = structuredClone(base);
  current.active_task_id = "other";
  current.tasks[0].activities[0].config.x = 2;
  current.tasks[0].activities.splice(1, 1);
  current.tasks[0].transitions.push({ id: "e", source: "a", target: "a" });
  current.tasks.push({ id: "t2", name: "New", activities: [], transitions: [] });
  current.resources = [];
  current.properties.local[0].value = "2";
  current.properties.local[1].value = "enc2";
  current.description = "added";
  const changes = versions.diffProjects(base, current).map(change => `${change.kind}:${change.name}:${change.change}`);
  assert.deepEqual(changes, ["Activity:A:changed", "Activity:B:removed", "Flow:Transitions and loops:changed", "Task:New:added",
    "Connection:HTTP:removed", "Property:k:changed", "Property:pw:changed", "Project setting:description:added"]);
  const lines = versions.lineDiff("a\nb\nc\nd", "a\nB\nc\nd\ne");
  assert.deepEqual(lines.filter(line => line.type !== "same").map(line => `${line.type}:${line.text}`), ["remove:b", "add:B", "add:e"]);
  const collapsed = versions.collapseDiff(versions.lineDiff(Array.from({ length: 20 }, (_, i) => `l${i}`).join("\n"), Array.from({ length: 20 }, (_, i) => i === 10 ? "X" : `l${i}`).join("\n")), 2);
  assert.deepEqual(collapsed.map(line => line.type), ["skip", "same", "same", "remove", "add", "same", "same", "skip"]);
});

test("snippets are stored per user, replaced by name, capped and remap internal references", () => {
  const storage = memoryStorage();
  const selection = { activities: [{ id: "Parse", name: "Parse", type: "json", config: {}, position: { x: 0, y: 0 } },
    { id: "Send", name: "Send", type: "http", config: { body: "${Parse.output.id} ${ParseAll.x} ${activities.Parse.output}" }, position: { x: 1, y: 1 } }], transitions: [], groups: [] };
  const saved = snippets.saveSnippet(" Order ", "desc", selection, storage);
  assert.equal(saved.name, "Order");
  snippets.saveSnippet("order", "", selection, storage);
  assert.equal(snippets.loadSnippets(storage).length, 1, "same name replaces");
  assert.throws(() => snippets.saveSnippet("", "", selection, storage), /Name the snippet/);
  assert.throws(() => snippets.saveSnippet("x", "", { ...selection, activities: [] }, storage), /Select one or more/);
  snippets.deleteSnippet(snippets.loadSnippets(storage)[0].id, storage);
  assert.deepEqual(snippets.loadSnippets(storage), []);
  const remapped = snippets.rewriteReferences(selection.activities[1].config, { Parse: "Parse_2", Send: "Send_2" });
  assert.equal(remapped.body, "${Parse_2.output.id} ${ParseAll.x} ${activities.Parse_2.output}");
  const swapped = snippets.rewriteReferences({ v: "${A} ${B}" }, { A: "B", B: "A" });
  assert.equal(swapped.v, "${B} ${A}", "renames are applied in one pass");
});

test("MYPYUnit assertion helpers keep one check per row", () => {
  const row = { on: "result", path: "/x", equals: 1 };
  assert.equal(assertions.assertionCheck(row), "equals");
  assert.deepEqual(assertions.withAssertionCheck(row, "range"), { on: "result", path: "/x", range: { min: 0 } });
  assert.deepEqual(assertions.withAssertionCheck(row, "missing"), { on: "result", path: "/x", exists: false });
  assert.equal(assertions.assertionCheck({ path: "", type: "string" }), "type");
  assert.deepEqual(assertions.withAssertionTarget(row, "log", () => ({})), { on: "log", level: "ERROR", exists: true });
  assert.deepEqual(assertions.withAssertionTarget({ on: "log", level: "ERROR" }, "output", () => ({ task: "t", activity: "a" })),
    { task: "t", activity: "a", path: "", exists: true, on: "output" });
  assert.equal(assertions.assertionProblem({ on: "log" }), "Choose a level or message text to look for.");
  assert.equal(assertions.assertionProblem({ path: "", matches: "(" }), "This regular expression is not valid.");
  assert.equal(assertions.assertionProblem({ path: "", range: { min: 3, max: 1 } }), "The minimum is greater than the maximum.");
  assert.equal(assertions.rangeBound(" "), undefined);
  assert.equal(assertions.rangeBound("x"), null);
  assert.equal(assertions.rangeBound("2.5"), 2.5);
});

test("unused items report only objects nothing references or mentions", () => {
  const project = {
    active_environment: "local",
    tasks: [
      { id: "main", name: "Main", kind: "starter", activities: [
        { id: "call", name: "Call", type: "call_task", config: { taskId: "used-sub", resourceId: "http-used", body: "${properties.usedKey}" } },
        { id: "script", name: "Script", type: "script", config: { script: "getMinaProperty('scriptKey')", schemaId: "schema-used" } }], transitions: [] },
      { id: "used-sub", name: "Used", kind: "subtask", activities: [], transitions: [] },
      { id: "lonely-sub", name: "Lonely", kind: "subtask", activities: [], transitions: [] },
    ],
    resources: [{ id: "http-used", name: "HTTP", config: {} }, { id: "db-unused", name: "DB", config: {} },
      { id: "lib-conn", name: "Lib", config: {}, library_origin: { alias: "x", public: true } }],
    schemas: [{ id: "schema-used", name: "Order", content: "{}" }, { id: "schema-unused", name: "Invoice", content: "{}" }],
    properties: { local: [{ key: "usedKey", value: "1" }, { key: "scriptKey", value: "2" }, { key: "staleKey", value: "3" }, { key: "advanced.retryCount", value: 3 }, { key: "runtime.logDirectory", value: "" }],
      production: [{ key: "prodOnly", value: "4" }] },
  };
  const rows = unused.unusedItems(project).map(row => `${row.kind}:${row.name}`);
  assert.deepEqual(rows, ["Connection:DB", "Schema:Invoice", "Task:Lonely", "Property:prodOnly", "Property:staleKey"]);
});

test("Debug with mocks lists only suites that have mocks", async () => {
  const entry = moduleUrl(entrySource);
  const { mockSuiteChoices } = await import(moduleUrl((await read("executionSetup.ts")).replace('"./taskEntry"', JSON.stringify(entry))));
  assert.deepEqual(mockSuiteChoices({
    Orders: { cases: [{ name: "ok", mocks: [{}, {}] }, { mocks: [] }] }, Empty: { cases: [{ name: "none" }] }, Bad: "x",
  }), [{ name: "Orders", mocks: 2, cases: [{ number: 1, name: "ok", mocks: 2 }, { number: 2, name: "Case 2", mocks: 0 }] }]);
});
