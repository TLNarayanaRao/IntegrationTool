import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true }, appType: "custom", logLevel: "silent" });
const { activityMappingIssues } = await vite.ssrLoadModule("/src/ActivityEditor.tsx");
test.after(() => vite.close());

const task = { id: "t", name: "T", kind: "subtask", activities: [], transitions: [], groups: [], input_schema: {},
  output_schema: { type: "object", required: ["Context"], properties: { Context: { type: "object", required: ["id", "kind"],
    properties: { id: { type: "string" }, kind: { type: "string" } } } } } };
const missing = inputMappings => activityMappingIssues({ id: "end", name: "End", type: "end", config: { inputMappings } }, task, [task], [], [], true).map(issue => issue.path);

test("fields mapped below result count as the task output, as the runtime unwraps them", () => {
  assert.deepEqual(missing({ result: "${last}" }), []);
  assert.deepEqual(missing({ "result.Context": "${last.Context}" }), []);
  assert.deepEqual(missing({ "result.Context.id": "${last.id}", "result.Context.kind": '"new"' }), []);
  assert.deepEqual(missing({ "Context.id": "${last.id}", "Context.kind": '"new"' }), []);
});

test("a field that really is missing is still reported", () => {
  assert.deepEqual(missing({ "result.Context.id": "${last.id}" }), ["result.Context.kind"]);
  // Beside another field nothing is unwrapped, so Context is missing from the output.
  assert.ok(missing({ "result.Context": "${last.Context}", other: '"x"' }).some(path => path.startsWith("Context")));
});
