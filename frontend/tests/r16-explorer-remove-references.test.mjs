// Round 16 · Project Explorer "Remove" warns when a task, connection or schema is still used.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const scriptUrl = source => "data:text/javascript;base64," + Buffer.from(
  ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText).toString("base64");
const names = scriptUrl(await readFile(new URL("../src/studioObjectName.ts", import.meta.url), "utf8"));
const mapperRules = scriptUrl(await readFile(new URL("../src/mapperLoopMappings.ts", import.meta.url), "utf8"));
const source = await readFile(new URL("../src/projectSearch.ts", import.meta.url), "utf8");
const { removalWarning } = await import(scriptUrl(source
  .replace('"./studioObjectName"', JSON.stringify(names))
  .replace('"./mapperLoopMappings"', JSON.stringify(mapperRules))));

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
  schemas: [{ id: "format", name: "Rows.json", content: "{}" }],
  properties: { local: [] },
};

test("removing a used task, connection or schema names where it is used", () => {
  assert.match(removalWarning(project, { kind: "resource", id: "bus" }), /used in 1 place: Publish \(Default\/Orders\)\. Removing it leaves that reference broken/);
  assert.match(removalWarning(project, { kind: "schema", id: "format" }), /Parse/);
  // The subtask's call to itself disappears with it and is not counted.
  assert.match(removalWarning(project, { kind: "task", id: "validate" }), /used in 1 place: Dispatch/);
});

test("removing an unused object needs no warning", () => {
  assert.equal(removalWarning(project, { kind: "resource", id: "idle" }), "");
  assert.equal(removalWarning(project, { kind: "task", id: "unused" }), "");
});

test("Project Explorer Remove shows the warning in its confirmation", async () => {
  const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(main, /search\.removalWarning\(project, \{ kind: type, id \}\)/);
  assert.match(main, /confirm\(`Remove this \$\{type\} from \$\{project\.name\}\?\$\{used \?/);
});
