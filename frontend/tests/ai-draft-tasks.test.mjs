import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const readSource = name => readFile(new URL(`../src/${name}.ts`, import.meta.url), "utf8");
const sources = await Promise.all([readSource("studioObjectName"), readSource("aiDraftTasks")]);
const code = ts.transpileModule(sources.join("\n").replace(/^import .*$/gm, ""), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { appendAiDraftTasks, resolveWorkspaceSubtask, reuseAiDraftSchemas } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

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
