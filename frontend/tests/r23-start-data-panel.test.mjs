// The Data panel lists the task input once, under Start, together with the caller's properties.
import assert from "node:assert/strict";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const editor = await vite.ssrLoadModule("/src/ActivityEditor.tsx");
const trace = await vite.ssrLoadModule("/src/mappingSourceTrace.ts");
const { startSuppliesTaskInput } = await vite.ssrLoadModule("/src/callProperties.ts");

const step = (id, type, config = {}) => ({ id, name: id, type, position: { x: 0, y: 0 }, config });
const task = (...activities) => ({ id: "Child", name: "Child", kind: "subtask", groups: [], activities,
  transitions: activities.slice(1).map((item, index) => ({ id: `t${index}`, source: activities[index].id, target: item.id, type: "success" })) });
const schema = JSON.stringify({ type: "object", properties: { order: { type: "object", properties: { id: { type: "string" } } }, amount: { type: "number" } } });
const main = { id: "Main", name: "Main", kind: "starter", groups: [], transitions: [],
  activities: [step("Call", "call_task", { taskId: "Child", inputMappings: { "$properties.0.name": "orderId", "$properties.0.value": "1" } })] };
const panel = (child, at = child.activities.length - 1) => {
  const sources = editor.upstreamActivitySources(child.activities[at], child, [main, child]);
  const html = renderToStaticMarkup(React.createElement(editor.DataSourcePane, { properties: [], sources, taskInput: "Main › Call" }));
  return { sources, html, rows: [...html.matchAll(/data-expression="([^"]+)"/g)].map(match => match[1]).filter(row => !/context\.(?!properties)/.test(row)) };
};

test("Start is the only place that lists the task input and shows the caller's properties", () => {
  const { html, rows } = panel(task(step("Start", "start", { interfaceSchemaText: schema }), step("Work", "log")));
  assert.deepEqual(rows, ["${Start}", "${Start.order}", "${Start.order.id}", "${Start.amount}", "${context.properties}", "${context.properties.orderId}"]);
  assert.ok(!html.includes("TASK INPUT<") && !html.includes("Initial task"));
  assert.equal(html.match(/Supplied by/g).length, 1);
});

test("a Start without a structure offers the whole input, not a payload field that does not exist", () => {
  const { sources, rows } = panel(task(step("Start", "start"), step("Work", "log")));
  assert.deepEqual(rows, ["${Start}", "${context.properties}", "${context.properties.orderId}"]);
  assert.ok(!editor.mappingCompletionPaths(sources).some(path => path.endsWith(".payload")));
});

test("Start stays open when other activities are between it and the mapping", () => {
  const { html } = panel(task(step("Start", "start", { interfaceSchemaText: schema }), step("One", "log"), step("Two", "log")));
  assert.match(html, /<details class="activity-source" open=""><summary>(?:(?!<\/summary>).)*<b>Start<\/b>/);
});

test("an older Start mapping that changes the input keeps both, because they differ", () => {
  const { rows, html } = panel(task(step("Start", "start", { interfaceSchemaText: schema, inputMappings: { amount: "1" } }), step("Work", "log")));
  assert.ok(rows.includes("${input.amount}") && rows.includes("${Start.amount}") && html.includes("TASK INPUT<"));
  assert.equal(rows.filter(row => row === "${context.properties.orderId}").length, 1);
});

test("a task without a Start before the activity still lists its input", () => {
  const { rows } = panel(task(step("Listen", "timer"), step("Work", "log")));
  assert.ok(rows.includes("${input}"));
});

test("last and input mappings both draw to the row under Start", () => {
  const { sources } = panel(task(step("Start", "start", { interfaceSchemaText: schema }), step("Work", "log")));
  for (const [from, to] of [["${last}", "${Start}"], ["${last.order.id}", "${Start.order.id}"], ["${input}", "${Start}"], ["${input.order.id}", "${Start.order.id}"],
    ["${Start.amount}", "${Start.amount}"], ["${context.properties.orderId}", "${context.properties.orderId}"]])
    assert.deepEqual(trace.traceExpression(from, sources), [to], from);
  assert.deepEqual(trace.inheritedMapping("o", "${input.order}", "o.id", sources), { expression: "${input.order.id}", missing: false });
  assert.equal(trace.inheritedMapping("o", "${input.order}", "o.nope", sources).missing, true);
});

test("Start supplies the input only when nothing is changed or left out", () => {
  const fields = [{ key: "order" }, { key: "order.id" }, { key: "amount" }];
  for (const [mappings, expected] of [[undefined, true], [{}, true], [{ payload: "${input}" }, true], [{ $occurrences: [] }, true],
    [{ order: "${input.order}", amount: "${input.amount}" }, true], [{ order: "${input.order}" }, false], [{ payload: "${input.order}" }, false],
    [{ order: "${input.amount}", amount: "${input.amount}" }, false], [{ $occurrences: [{ source: "x" }] }, false]])
    assert.equal(startSuppliesTaskInput({ inputMappings: mappings }, fields), expected, JSON.stringify(mappings));
});

test("the data icon is one centred wave", async () => {
  const { default: Icon } = await vite.ssrLoadModule("/src/DataNodeIcon.tsx");
  const html = renderToStaticMarkup(React.createElement(Icon));
  assert.match(html, /^<span class="mina-data-icon[^>]*><svg viewBox="0 0 24 24"[^>]*><path d="M2\.5 18C[^"]+21\.5 6"/);
});
