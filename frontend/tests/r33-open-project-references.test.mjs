// Opening or importing a project whose activity ids differ from their names renames every reference once.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const compile = code => ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React } }).outputText;
const source = name => fs.readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8").replace(/\r\n/g, "\n");
const load = (name, cache = {}) => {
  if (cache[name]) return cache[name];
  const module = { exports: {} };
  cache[name] = module.exports;
  new Function("require", "module", "exports", compile(source(`${name}.ts`)))(id => id.startsWith("./") ? load(id.slice(2), cache) : require(id), module, module.exports);
  return cache[name] = module.exports;
};
const main = source("main.tsx");
const part = (from, to) => { const start = main.indexOf(from), end = main.indexOf(to, start); assert.ok(start >= 0 && end > start, from); return main.slice(start, end); };
const code = `${part("const uniqueActivityName =", "const normalizeObjectNames")}
module.exports = normalizedTasks => { ${part("  const suiteActivityAliases = new Map", "  const fallback = structuredClone(initial);")} return migratedTasks; }`;
const module = { exports: {} };
new Function("module", "repairCopiedTask", "rewriteReferences", "activityReferenceName", "separateStackedActivities", compile(code))(
  module, task => task, load("activitySnippets").rewriteReferences, load("studioObjectName").activityReferenceName, activities => activities);
const open = task => module.exports([structuredClone(task)])[0];
const activity = (id, name, config = {}) => ({ id, name, type: "mapper", config, position: { x: 0, y: 0 } });

test("every form of a reference follows the new activity name", () => {
  const references = { "${read.id}": "${Read-Rows.id}", "${read[1].id}": "${Read-Rows[1].id}", "${activities.read.output.id}": "${Read-Rows.id}",
    'concat(${read[1].id},"x")': 'concat(${Read-Rows[1].id},"x")', "${reader.id}": "${reader.id}", "plain read.id text": "plain read.id text" };
  const opened = open({ id: "t", name: "T", activities: [activity("read", "Read-Rows"),
    activity("Map", "Map", { inputMappings: Object.keys(references), mappings: [{ target: "x", source: "read.id" }] })],
    transitions: [{ id: "e", source: "read", target: "Map", condition: "${read[1].id} = 1" }] });
  assert.deepEqual(opened.activities[1].config.inputMappings, Object.values(references));
  assert.equal(opened.activities[1].config.mappings[0].source, "Read-Rows.id");
  assert.deepEqual([opened.transitions[0].source, opened.transitions[0].condition], ["Read-Rows", "${Read-Rows[1].id} = 1"]);
});

test("names that move along a chain are not renamed twice", () => {
  const opened = open({ id: "t", name: "T", activities: [activity("Step-1", "Step-2"), activity("Step-2", "Step-3"),
    activity("End", "End", { a: "${Step-1.v}", b: "${Step-2.v}", c: "${activities.Step-1.output.v}" })], transitions: [] });
  assert.deepEqual(opened.activities[2].config, { a: "${Step-2.v}", b: "${Step-3.v}", c: "${Step-2.v}" });
});
