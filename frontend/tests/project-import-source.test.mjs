import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const read = name => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");
const load = name => import(`data:text/javascript;base64,${Buffer.from(ts.transpileModule(read(name),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString("base64")}`);
const { readProjectFolder } = await load("projectFolder.ts");
const { projectFileExtensions, projectPickerTypes } = await load("projectFiles.ts");
const folder = files => Object.entries(files).map(([path, value]) => ({
  webkitRelativePath: `Orders/${path}`, text: async () => typeof value === "string" ? value : JSON.stringify(value) }));

test("each project type limits the file window to its own extensions", () => {
  assert.deepEqual(projectFileExtensions("json"), [".json"]);
  assert.deepEqual(projectPickerTypes("zip")[0].accept, { "application/zip": [".zip"] });
  assert.deepEqual(projectPickerTypes("bwp")[0].accept, { "application/xml": [".bwp"] });
  assert.equal(projectFileExtensions().length, 7);
});

test("a structured project folder becomes one complete project", async () => {
  const { name, project, codeFiles } = await readProjectFolder(folder({
    "project.json": { id: "p1", name: "Orders", libraries: [], layout: { tasks: ["tasks/Default/main.json"], resources: ["resources/connections/Default/db.json"],
      schemas: ["schemas/Default/Order.xsd", "schemas/Default/Plain.xsd"], properties: ["properties/local.json"], packaging: "packaging.json" } },
    "tasks/Default/main.json": { id: "main", activities: [{ id: "a", config: { projectArtifact: "code/tax.py" } }] },
    "resources/connections/Default/db.json": { id: "db" },
    "schemas/Default/Order.xsd": "<xsd/>", "schemas/Default/Order.xsd.meta.json": { id: "s1", name: "Order.xsd", source_path: "Order.xsd", sample: true },
    "schemas/Default/Plain.xsd": "<plain/>",
    "properties/local.json": { environment: "local", values: [{ key: "k", value: "v" }] }, "packaging.json": { version: "2.0.0" }, "notes.txt": "ignored" }));
  assert.equal(name, "Orders");
  assert.equal(project.layout, undefined);
  assert.deepEqual([project.tasks[0].id, project.resources[0].id, project.packaging.version], ["main", "db", "2.0.0"]);
  assert.deepEqual(project.properties, { local: [{ key: "k", value: "v" }] });
  assert.deepEqual(project.schemas[0], { id: "s1", name: "Order.xsd", content: "<xsd/>", source_path: "Order.xsd", package_path: "Default", sample: true });
  assert.deepEqual([project.schemas[1].id, project.schemas[1].source_path], ["Plain", "Default/Plain.xsd"]);
  assert.deepEqual(codeFiles, ["code/tax.py"]);
});

test("older folders with the whole project in project.json still open", async () => {
  assert.equal((await readProjectFolder(folder({ "project.json": { id: "old", tasks: [] } }))).project.id, "old");
});

test("folder problems are explained", async () => {
  await assert.rejects(readProjectFolder(folder({ "a.txt": "x" })), /does not contain project\.json/);
  await assert.rejects(readProjectFolder(folder({ "project.json": { layout: { tasks: ["tasks/gone.json"] } } })), /Missing task: tasks\/gone\.json/);
  await assert.rejects(readProjectFolder(folder({ "project.json": { layout: { tasks: ["../x.json"] } } })), /Invalid task path/);
  await assert.rejects(readProjectFolder(folder({ "project.json": "{" })), /not valid JSON/);
});

test("every import entry point asks for the type first, in browsers and on the desktop", () => {
  const main = read("main.tsx"), dialog = read("ProjectSourceDialog.tsx");
  assert.match(main, /const openGenericProject = \(\) => setOpenSourceOpen\(true\);/);
  assert.match(main, /className="import-project" onClick=\{\(\) => setSourceOpen\(true\)\}/);
  assert.doesNotMatch(main, /importProject[=:] ?\{?importFromFileSystem/);
  assert.equal(main.match(/onLibrary=\{/g).length, 2);
  for (const type of ["mpackage", "mpkg", "zip", "json", "folder", "mlib"]) assert.ok(dialog.includes(`["${type}", `), type);
  assert.doesNotMatch(dialog, /legacy|\.bwp|\.ifproject/i);
  assert.match(dialog, /ModalLayer/);
});
