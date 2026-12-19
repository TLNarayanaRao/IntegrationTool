import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const readSource = name => readFile(new URL(`../src/${name}.ts`, import.meta.url), "utf8");
const sources = await Promise.all([readSource("studioObjectName"), readSource("aiDraftTasks")]);
const code = ts.transpileModule(sources.join("\n").replace(/^import .*$/gm, ""), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { validateAiDraftIds, appendAiDraftTasks, resolveWorkspaceSubtask, reuseAiDraftSchemas, mergeAiSuites, rebindAiAssets } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

test("AI drafts allocate new task identities and retain existing and generated subtask references", () => {
  const existing = { id: "clean-orders", name: "Clean-Orders", package_path: "Existing", kind: "subtask" };
  const shared = { id: "audit", name: "Audit", package_path: "Shared", kind: "subtask" };
  const resource = { id: "route-service", name: "Deliver-Orders", package_path: "Integration/Drafts" };
  const workspace = { tasks: [existing, shared], resources: [resource], schemas: [] };
  const call = config => ({ type: "call_task", config });
  const generated = [
    {
      id: "deliver", name: "Deliver Orders", kind: "starter", activities: [
        call({ taskId: "Generated/Clean Orders" }),
        call({ taskId: "audit" }),
        call({ taskId: "clean-orders", dynamicTaskId: "${properties.whichTask}" }),
        call({ dynamicTaskId: "  clean-orders  " }),
      ],
    },
    { id: "clean-orders", name: "Clean Orders", package_path: "Generated", kind: "subtask", activities: [] },
  ];
  const original = structuredClone({ workspace, generated });
  const [starter, child] = appendAiDraftTasks(workspace, generated, "Integration/Drafts");

  assert.equal(starter.name, "Deliver-Orders-2");
  assert.equal(child.id, "clean-orders-2");
  assert.equal(child.name, "Clean-Orders-2");
  assert.equal(child.package_path, "Integration/Drafts");
  assert.deepEqual(starter.activities.map(activity => activity.config), [
    { taskId: child.id }, { taskId: "audit" },
    { taskId: child.id, dynamicTaskId: "${properties.whichTask}" }, { dynamicTaskId: child.id },
  ]);
  assert.equal(resolveWorkspaceSubtask([...workspace.tasks, child], "Clean Orders"), existing);
  assert.deepEqual({ workspace, generated }, original);
});

test("AI drafts reuse XSDs by project path and reject ambiguous imports", () => {
  const original = { id: "types", name: "types.xsd", source_path: "orders/types.xsd", content: "<schema />" };
  const duplicate = { ...original, id: "generated-types", source_path: "./orders\\types.xsd" };
  const distinct = { ...original, id: "invoice-types", source_path: "invoices/types.xsd" };
  const aliases = new Map();
  assert.deepEqual(reuseAiDraftSchemas([original], [duplicate, distinct], aliases), [distinct]);
  assert.equal(aliases.get(duplicate.id), original.id);
  assert.throws(() => reuseAiDraftSchemas([original], [{ ...duplicate, content: "<other />" }], aliases),
    /XSD path “orders\/types.xsd” conflicts/);
  assert.throws(() => reuseAiDraftSchemas([original, duplicate], [duplicate], aliases), /conflicts/);
  assert.throws(() => reuseAiDraftSchemas([], [distinct, { ...distinct, id: "other" }], aliases), /more than once/);
});

test("AI drafts reuse identical saved JSON schemas by qualified path", () => {
  const source = { id: "in", name: "order.json", source_path: "incoming/order.json", content: '{"type":"object"}' };
  const target = { ...source, id: "out", source_path: "outgoing/order.json" };
  const generated = { ...source, id: "generated-in", source_path: "./incoming\\order.json" };
  const changed = { ...target, id: "new-out", content: '{"type":"string"}' };
  const aliases = new Map();
  assert.deepEqual(reuseAiDraftSchemas([source, target], [generated, changed], aliases), [changed]);
  assert.equal(aliases.get(generated.id), source.id);
  assert.equal(aliases.has(changed.id), false);
});

test("Router replacement keeps the existing ID and remaps the generated child and tests", () => {
  const workspace = { tasks: [], resources: [], schemas: [] };
  const path = "${tasks.main.activities.lookup.output}";
  const tasks = [
    { id: "router", name: "Router", kind: "starter", activities: [
      { type: "call_task", config: { taskId: "main" } },
      { type: "log", config: { message: path, literal: "__mina_constant__:" + path } },
    ], transitions: [{ condition: path }], groups: [{ config: { source: path } }] },
    { id: "main", name: "Main", kind: "subtask", activities: [] },
  ];
  const added = appendAiDraftTasks(workspace, tasks, "Default", { id: "main", name: "Orders" });
  assert.deepEqual(added.map(t => t.id), ["main", "main-2"]);
  const [router] = added;
  assert.equal(router.activities[0].config.taskId, "main-2");
  assert.equal(router.activities[1].config.literal, "__mina_constant__:" + path);
  for (const expression of [router.activities[1].config.message, router.transitions[0].condition, router.groups[0].config.source])
    assert.equal(expression, "${tasks.main-2.activities.lookup.output}");
  const existing = { test_suites: { Routing: { cases: [] } } };
  const generated = { tasks, test_suites: { Routing: { cases: [
    { task: "router", mocks: [{ task: "main" }], verifyOrder: [{ task: "main" }] }
  ] } } };
  const result = mergeAiSuites(existing, generated, added)["Routing 2"].cases[0];
  assert.deepEqual(result, { task: "main", mocks: [{ task: "main-2" }], verifyOrder: [{ task: "main-2" }] });
  assert.equal(tasks[0].activities[1].config.message, path);
});

test("asset aliases preserve payload IDs and rebind schema variables and connector dependencies", () => {
  const cfg = { connectionId:"db", schema_id:"order", formatAssetId:"order",
    inputMappings: { "payload.resourceId":"db", payload:{ schemaId:"order" } }, value:{resourceId:"db"} };
  const next = rebindAiAssets(cfg, new Map([["db","db-2"]]), new Map([["order","order-2"]]));
  assert.deepEqual(next, {...cfg, connectionId:"db-2", schema_id:"order-2", formatAssetId:"order-2"});
});

test('appending a suite with a maximum length title keeps the saved project valid', () => {
  const title = 'A'.repeat(120);
  const suite = { cases: [{ task:'main' }] };
  const current = { test_suites:{[title]:suite} };
  const generated = { test_suites:{[title]:suite}, tasks:[{id:'main'}] };
  const merged = mergeAiSuites(current, generated, [{id:'main-2'}]);
  assert.equal(merged[title].cases[0].task, 'main');
  assert.equal(merged['A'.repeat(118) + ' 2'].cases[0].task, 'main-2');
});

test("draft validation runs before bindings can hide duplicate source IDs", () => {
  const rows = [{id:"Orders"}];
  const draft = {tasks:rows, schemas:rows, resources:rows};
  validateAiDraftIds({tasks:rows});
  validateAiDraftIds(draft);
  for (const key of Object.keys(draft)) {
    for (const id of ["orders", "Orders", " "])
      assert.throws(() => validateAiDraftIds({...draft, [key]:[...rows, {id}]}), /present and unique/);
  }
});

test("appending the same XML sample reuses its schema without merging distinct samples", () => {
  const original = {id:"saved", name:"order.xml", source_path:"in/order.xml", content:"<order/>"};
  const repeated = {...original, id:"generated"};
  const other = {...original, id:"other", source_path:"out/order.xml"};
  const changed = {...original, id:"new", content:"<order id='2'/>"};
  const aliases = new Map();
  assert.deepEqual(reuseAiDraftSchemas([original], [repeated, other, changed], aliases), [other, changed]);
  assert.equal(rebindAiAssets({schemaId:"generated"}, new Map(), aliases).schemaId, "saved");
});

test("AI Build never binds an ambiguous call to an unrelated existing task", () => {
  const workspace = {tasks:[{id:"legacy",name:"Read",kind:"subtask"}], resources:[],schemas:[]};
  const tasks = [
    {id:"router",name:"Router",activities:[{type:"call_task",config:{taskId:"Read"}}]},
    ...["A","B"].map(folder=>({id:"read-"+folder,name:"Read",package_path:folder,kind:"subtask",activities:[]}))
  ];
  assert.throws(()=>appendAiDraftTasks(workspace,tasks,"Draft"),/Ambiguous generated/);
  tasks[0].activities[0].config.taskId = "B/Read";
  assert.equal(appendAiDraftTasks(workspace,tasks,"Draft")[0].activities[0].config.taskId,"read-B");
});

test("identical filenames without explicit source paths stay package-local", () => {
  const saved = {id:"old",name:"Order.xsd",package_path:"Billing",content:"<schema/>"};
  const other = {...saved,id:"new",package_path:"Shipping"};
  const aliases = new Map();
  assert.deepEqual(reuseAiDraftSchemas([saved],[other],aliases),[other]);
  assert.equal(aliases.size,0);
});

test("generated suites honor per-suite UTF-8 size after task ID rebinding", () => {
  const generated = {tasks:[{id:"a"}],test_suites:{Large:{cases:[{task:"a",input:"é".repeat(524260)}]}}};
  assert.throws(()=>mergeAiSuites({},generated,[{id:"a".repeat(60)}]), /1 MiB/);
  assert.equal(generated.test_suites.Large.cases[0].task,"a");
});
