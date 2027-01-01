// Project Explorer packages, environment properties, and the loop and condition editors.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");
const url = source => "data:text/javascript;base64," + Buffer.from(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString("base64");
const names = url(await read("studioObjectName.ts"));
const { pathAfterRemoval, removePackage } = await import(url((await read("packageRemoval.ts")).replace('"./studioObjectName"', JSON.stringify(names))));
const exactNumbers = url(await read("exactNumbers.ts"));
const { pickerDateTime, propertyViewError } = await import(url((await read("propertyValues.ts")).replace('"./exactNumbers"', JSON.stringify(exactNumbers))));
const main = await read("main.tsx");

const project = () => ({
  tasks: [
    { id: "a", name: "Receive", package_path: "Orders" }, { id: "b", name: "Validate", package_path: "Orders/Checks" },
    { id: "c", name: "Bill", package_path: "Billing" }, { id: "lib", name: "Log", package_path: "Orders", library_origin: { alias: "ops" } },
  ],
  resources: [{ id: "r", name: "Db", package_path: "Orders" }], schemas: [],
  object_packages: { tasks: ["Orders", "Orders/Checks", "Orders/Empty"], resources: ["Orders"] },
});

test("removing a package moves its contents up one level", () => {
  assert.equal(pathAfterRemoval("Orders", "Orders"), "Default");
  assert.equal(pathAfterRemoval("Orders/Checks", "Orders"), "Checks");
  assert.equal(pathAfterRemoval("A/B/C", "A/B"), "A/C");
  assert.equal(pathAfterRemoval("OrdersOld", "Orders"), "OrdersOld");
  const before = project(), { project: after, moved, error } = removePackage(before, "tasks", "Orders");
  assert.equal(error, "");
  assert.equal(moved, 2);
  assert.deepEqual(after.tasks.map(item => item.package_path), ["Default", "Checks", "Billing", "Orders"]);
  assert.deepEqual(after.object_packages, { tasks: ["Checks", "Empty"], resources: ["Orders"] });
  assert.equal(after.resources, before.resources);
  assert.deepEqual(before, project());
});

test("a package is kept when its contents would clash, and Default always is", () => {
  const value = project();
  value.schemas.push({ id: "s", name: "receive", package_path: "Default" });
  const result = removePackage(value, "tasks", "Orders");
  assert.match(result.error, /Orders was not removed.*already exists/);
  assert.equal(result.project, value);
  assert.match(removePackage(value, "tasks", "Default").error, /cannot be removed/);
});

test("checking a new package name never changes state while the dialog renders", () => {
  const check = main.slice(main.indexOf("const packageDestinationConflict"), main.indexOf("const saveObjectPackage"));
  assert.ok(check.length > 100);
  assert.doesNotMatch(check, /\bset[A-Z]\w*\(/);
  assert.match(main.slice(main.indexOf("const saveObjectPackage")), /^[\s\S]{0,400}if \(renaming\) setNavigation\(/);
});

test("text views refuse rows they would lose, and zoned dates stay visible", () => {
  const row = (key, value = "x") => ({ key, value, data_type: "string" });
  assert.equal(propertyViewError([row("a"), row("b", "1\n2")], "json"), "");
  assert.match(propertyViewError([row("b", "1\n2")], "plain"), /more than one line/);
  assert.match(propertyViewError([row("a"), row("a")], "json"), /listed twice/);
  assert.match(propertyViewError([row(" ")], "plain"), /without a name/);
  assert.equal(pickerDateTime("2026-01-02T03:04"), true);
  assert.equal(pickerDateTime(""), true);
  assert.equal(pickerDateTime("2026-01-02T03:04:05Z"), false);
  assert.equal(pickerDateTime("${properties.start}"), false);
});

test("loop, condition and property edits are not lost silently", async () => {
  const condition = await read("TransitionConditionEditor.tsx"), properties = await read("PropertyEditorDialog.tsx");
  assert.match(main, /Discard your changes to this loop\?/);
  assert.match(condition, /Discard your changes to this condition\?/);
  assert.doesNotMatch(condition, /onClick=\{onClose\}/);
  assert.match(properties, /await askToDelete\(\{\s*title: removed\.length === 1/);
  assert.match(main, /are not stored yet\. Refresh and lose them\?/);
  assert.match(main, /Keep at least one environment that is not production/);
});
