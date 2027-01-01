// Round 16 · Property Editor: renaming a key in the table uses the safe
// Rename and Update References path (studioRefactor.planPropertyRename).
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";
import { linkPropertyNames } from "./property-names-source.mjs";

const moduleUrl = source => `data:text/javascript;base64,${Buffer.from(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString("base64")}`;
const exactNumbers = moduleUrl(await readFile(new URL("../src/exactNumbers.ts", import.meta.url), "utf8"));
const load = async path => {
  const source = await readFile(new URL(path, import.meta.url), "utf8");
  return import(moduleUrl(linkPropertyNames(source).replace('"./exactNumbers"', JSON.stringify(exactNumbers))));
};
const r = await load("../src/studioRefactor.ts");

const project = () => ({
  id: "p", name: "P", active_environment: "local",
  tasks: [{ id: "t", name: "T", activities: [{ id: "a", name: "A", type: "kafka", config: { topic: "${properties.orders.topic}", other: "${properties.keep}" } }],
    transitions: [{ id: "e", source: "a", target: "b", condition: "${properties.orders.topic} = 'x'" }] }],
  resources: [], schemas: [],
  properties: {
    local: [{ key: "orders.topic", value: "o", data_type: "string" }, { key: "keep", value: "k", data_type: "string" },
      { key: "alias", value: "${properties.orders.topic}", data_type: "string" }],
    qa: [{ key: "orders.topic", value: "qa", data_type: "string" }],
  },
});
const rows = p => p.properties.local.map(item => ({ ...item }));

test("an in-table key rename updates references and every environment", () => {
  const p = project();
  const items = rows(p); items[0].key = "orders.name";
  const plan = r.planPropertyEditorSave(p, "local", items, p.properties.local.map(item => item.key));
  assert.equal(plan.error, "");
  assert.deepEqual(plan.renamed, [["orders.topic", "orders.name"]]);
  const task = plan.project.tasks[0];
  assert.equal(task.activities[0].config.topic, "${properties.orders.name}");
  assert.equal(task.activities[0].config.other, "${properties.keep}");
  assert.equal(task.transitions[0].condition, "${properties.orders.name} = 'x'");
  assert.deepEqual(plan.project.properties.qa.map(item => item.key), ["orders.name"]);
  assert.equal(plan.project.properties.local.find(item => item.key === "alias").value, "${properties.orders.name}");
  assert.ok(plan.changes >= 4);
});

test("value edits without renames change only this environment", () => {
  const p = project();
  const items = rows(p); items[1].value = "changed";
  items.push({ key: "new.key", value: "n", data_type: "string" });
  const plan = r.planPropertyEditorSave(p, "local", items, [...p.properties.local.map(item => item.key), undefined]);
  assert.equal(plan.error, "");
  assert.deepEqual(plan.renamed, []);
  assert.equal(plan.project.tasks, p.tasks);
  assert.deepEqual(plan.project.properties.local.map(item => item.key), ["orders.topic", "keep", "alias", "new.key"]);
  assert.equal(plan.project.properties.qa, p.properties.qa);
});

test("an invalid or clashing rename is refused with a message", () => {
  const p = project();
  const bad = rows(p); bad[0].key = "orders..x";
  assert.match(r.planPropertyEditorSave(p, "local", bad, p.properties.local.map(item => item.key)).error, /Cannot rename "orders.topic"/);
  const p2 = project(); p2.properties.qa.push({ key: "taken", value: 1, data_type: "integer" });
  const clash = rows(p2); clash[1].key = "taken";
  const plan = r.planPropertyEditorSave(p2, "local", clash, p2.properties.local.map(item => item.key));
  assert.equal(plan.project, null);
  assert.match(plan.error, /already exists/);
});

test("renaming onto a deleted row's name and chained renames work", () => {
  const p = project();
  // Delete "keep" and rename orders.topic → keep.
  const items = rows(p).filter(item => item.key !== "keep"); items[0].key = "keep";
  const plan = r.planPropertyEditorSave(p, "local", items, ["orders.topic", "alias"]);
  assert.equal(plan.error, "");
  assert.equal(plan.project.tasks[0].activities[0].config.topic, "${properties.keep}");
  // keep → kept and orders.topic → keep in one save.
  const p2 = project();
  const chained = rows(p2); chained[0].key = "keep"; chained[1].key = "kept";
  const plan2 = r.planPropertyEditorSave(p2, "local", chained, p2.properties.local.map(item => item.key));
  assert.equal(plan2.error, "");
  assert.deepEqual(plan2.renamed, [["keep", "kept"], ["orders.topic", "keep"]]);
  assert.equal(plan2.project.tasks[0].activities[0].config.other, "${properties.kept}");
  assert.equal(plan2.project.tasks[0].activities[0].config.topic, "${properties.keep}");
});

test("a renamed key that is re-added as a new row is not a rename", () => {
  const p = project();
  const items = rows(p); items[0].key = "orders.copy";
  items.push({ key: "orders.topic", value: "o2", data_type: "string" });
  const plan = r.planPropertyEditorSave(p, "local", items, [...p.properties.local.map(item => item.key), undefined]);
  assert.deepEqual(plan.renamed, []);
  assert.equal(plan.project.tasks[0].activities[0].config.topic, "${properties.orders.topic}");
});

test("the Property Editor is lazy, uses ModalLayer with Escape, and saves through the safe rename", async () => {
  const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  const dialog = await readFile(new URL("../src/PropertyEditorDialog.tsx", import.meta.url), "utf8");
  assert.match(main, /deferredDialog\(\(\) => import\("\.\/PropertyEditorDialog"\)\)/);
  assert.doesNotMatch(main, /^function PropertyEditor\(/m);
  assert.match(dialog, /planPropertyEditorSave/);
  assert.match(dialog, /<ModalLayer[^>]*onEscape=\{close\}/);
  assert.match(dialog, /role="dialog"/);
  assert.match(dialog, /aria-label=\{`Delete \$\{label\}`\}/);
  // Switching from the JSON or plain text view keeps the typed edits.
  assert.match(dialog, /Keep edits made in the JSON or plain text view/);
  // Plain text values are checked on Apply, not turned into NaN/null while parsing.
  assert.doesNotMatch(dialog, /value = Number\(value\)/);
  assert.match(dialog, /value: match\[3\], data_type/);
});

// The Studio API converts typed values on every save and refuses the whole
// project when one fails, so a bad value used to break every later autosave.
test("table values are stored with their declared type, and bad values are explained before saving", async () => {
  const v = await load("../src/propertyValues.ts");
  assert.deepEqual(v.typedPropertyValue({ key: "n", value: " 42 ", data_type: "integer" }).value, 42);
  assert.deepEqual(v.typedPropertyValue({ key: "n", value: "1.5", data_type: "number" }).value, 1.5);
  assert.equal(v.typedPropertyValue({ key: "n", value: "9007199254740993", data_type: "long" }).value, "9007199254740993");
  assert.equal(v.typedPropertyValue({ key: "b", value: "False", data_type: "boolean" }).value, false);
  assert.equal(v.typedPropertyValue({ key: "b", value: "on", data_type: "boolean" }).value, true);
  assert.deepEqual(v.typedPropertyValue({ key: "j", value: '{"a":1}', data_type: "json" }).value, { a: 1 });
  assert.equal(v.typedPropertyValue({ key: "j", value: "plain", data_type: "json" }).value, "plain");
  assert.throws(() => v.typedPropertyValue({ key: "r", value: "${properties.x}", data_type: "integer" }), /r must be a whole number/);
  assert.throws(() => v.typedPropertyValue({ key: "x", value: "0x10", data_type: "number" }), /x must be a number/);
  assert.equal(v.typedPropertyValue({ key: "x", value: "-1.5e3", data_type: "number" }).value, -1500);
  assert.equal(v.typedPropertyValue({ key: "e", value: "", data_type: "integer" }).value, "");
  assert.throws(() => v.typedPropertyValue({ key: "retry", value: "3x", data_type: "integer" }), /retry must be a whole number/);
  assert.throws(() => v.typedPropertyValue({ key: "flag", value: "maybe", data_type: "boolean" }), /flag must be true or false/);
  const dialog = await readFile(new URL("../src/PropertyEditorDialog.tsx", import.meta.url), "utf8");
  assert.match(dialog, /typedPropertyValue\(\{ \.\.\.item, key \}\)/);
  // A number the browser would change is refused, or kept as text where the Studio API reads it exactly.
  for (const value of ["1e999", "12345678901234567.89"]) assert.throws(() => v.typedPropertyValue({ key: "x", value, data_type: "number" }), /more digits than a number keeps/);
  for (const value of ["3.14159265358979323846", "1e21", "9007199254740992", "-0.10"]) assert.equal(v.typedPropertyValue({ key: "x", value, data_type: "number" }).value, Number(value));
  assert.equal(v.typedPropertyValue({ key: "j", value: '{"id":12345678901234567890}', data_type: "json" }).value, '{"id":12345678901234567890}');
  assert.deepEqual(v.typedPropertyValue({ key: "j", value: '{"id":"12345678901234567890"}', data_type: "json" }).value, { id: "12345678901234567890" });
});
