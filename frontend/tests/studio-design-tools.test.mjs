// Arrange Task, Compare Environments, Design Document and Control Plane sign-in.
import test, { after } from "node:test";
import { createServer } from "vite";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const read = name => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");
const encode = code => `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`;
const compile = name => ts.transpileModule(read(name), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const compareUrl = encode(compile("environmentCompare.ts"));
const { arrangeTask } = await import(encode(compile("taskLayout.ts")));
const { compareEnvironments, addMissingProperties } = await import(compareUrl);
const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const { designDocument } = await vite.ssrLoadModule("/src/designDocument.ts");

const step = (id, type = "basic", x = 0, y = 0) => ({ id, type, name: id, position: { x, y } });
const link = (source, target) => ({ source, target });
const overlap = (a, b) => Math.abs(a.x - b.x) < 104 && Math.abs(a.y - b.y) < 94;

test("a task is arranged in execution order without overlaps", () => {
  const items = [step("end", "end"), step("b"), step("a"), step("start", "start"), step("error"), step("loose")];
  const { activities } = arrangeTask(items, [link("start", "a"), link("a", "b"), link("a", "error"), link("b", "end"), link("error", "end"), link("b", "a")]);
  assert.ok(activities.start.x < activities.a.x && activities.a.x < activities.b.x && activities.b.x < activities.end.x);
  assert.equal(activities.b.x, activities.error.x);
  assert.ok(activities.loose.y > Math.max(activities.b.y, activities.error.y));
  const places = Object.values(activities);
  assert.equal(places.length, items.length);
  places.forEach((place, index) => places.slice(index + 1).forEach(other => assert.ok(!overlap(place, other))));
});

test("groups keep their members together and exclude other activities", () => {
  const groups = [{ id: "outer", member_activity_ids: ["a"], position: { x: 0, y: 0 } }, { id: "inner", member_activity_ids: ["b"], parent_group_id: "outer", position: { x: 0, y: 0 } },
    { id: "empty", member_activity_ids: [], position: { x: 0, y: 0 } }];
  const layout = arrangeTask([step("start", "start"), step("a"), step("b"), step("side"), step("end", "end")],
    [link("start", "a"), link("a", "b"), link("start", "side"), link("b", "end"), link("side", "end")], groups);
  const { a, b, side } = layout.activities;
  const frame = { left: Math.min(a.x, b.x - 42) - 42, right: Math.max(a.x, b.x) + 104 + 84, top: Math.min(a.y, b.y - 54) - 54, bottom: Math.max(a.y, b.y) + 94 + 70 };
  assert.ok(side.x + 104 <= frame.left || side.x >= frame.right || side.y + 94 <= frame.top || side.y >= frame.bottom);
  assert.ok(layout.groups.empty);
  // A damaged parent loop must not hang Studio or lose activities.
  const loop = arrangeTask([step("a"), step("b")], [link("a", "b")], [{ ...groups[0], parent_group_id: "inner" }, groups[1]]);
  assert.equal(Object.keys(loop.activities).length, 2);
});

test("a long task is arranged quickly", () => {
  const items = Array.from({ length: 400 }, (_, index) => step(`s${index}`));
  const started = performance.now();
  const { activities } = arrangeTask(items, items.slice(1).map((item, index) => link(`s${index}`, item.id)));
  assert.equal(Object.keys(activities).length, 400);
  assert.ok(performance.now() - started < 2000);
});

const properties = {
  local: [{ key: "db.url", value: "a", data_type: "string" }, { key: "db.password", value: "hunter", data_type: "password" }, { key: "same", value: 1, data_type: "integer" }],
  qa: [{ key: "db.url", value: "b", data_type: "string" }, { key: "same", value: 1, data_type: "integer" }],
};
test("environments are compared and secrets stay hidden", () => {
  const rows = compareEnvironments(properties, ["local", "qa"]);
  assert.deepEqual(rows.map(row => [row.key, row.status]), [["db.password", "missing"], ["db.url", "different"], ["same", "same"]]);
  assert.ok(!JSON.stringify(rows).includes("hunter"));
  const result = addMissingProperties(properties, ["local", "qa"], ["db.password"]);
  assert.equal(result.added, 1);
  assert.deepEqual(result.properties.qa.at(-1), { key: "db.password", value: "", data_type: "password" });
  assert.equal(properties.qa.length, 2);
  assert.equal(result.properties.local, properties.local);
});

test("the design document is escaped and leaves values out", () => {
  const hostile = "<img src=x onerror=alert(1)>";
  const html = designDocument({ name: hostile, description: hostile, properties, resources: [{ id: "r", name: "Orders DB", type: "jdbc", config: { password: "topsecret" } }],
    tasks: [{ id: "t", name: hostile, kind: "starter", activities: [step("start", "start"), { ...step(hostile, "jdbc", 200), config: { operation: "insert", resourceId: "r", password: "topsecret" } }],
      transitions: [{ ...link("start", hostile), condition: hostile }], groups: [{ id: "g", name: hostile, type: "scope", member_activity_ids: [hostile] }] }] });
  assert.ok(!html.includes("<img"));
  for (const secret of ["topsecret", "hunter"]) assert.ok(!html.includes(secret));
  assert.match(html, /Orders DB/);
  assert.match(html, /<svg role="img"/);
});

test("Studio offers the new tools and account sign-in where a Control Plane is used", () => {
  const main = read("main.tsx"), signIn = read("ControlPlaneSignIn.tsx");
  for (const label of ["Arrange Task", "Compare Environments", "Design Document"]) assert.match(main, new RegExp(`label: "${label}"`));
  assert.match(main, /Not built from your requirement/);
  for (const name of ["DeploymentExplorer.tsx", "IntegrationLibraries.tsx"]) assert.match(read(name), /<ControlPlaneSignIn /);
  assert.doesNotMatch(signIn, /localStorage|sessionStorage/);
});

test("Studio deploys to the Sandbox only, without any sign-in field", () => {
  const dialog = read("PackageDialog.tsx"), main = read("main.tsx");
  assert.doesNotMatch(dialog, /ControlPlaneSignIn|credential:|teamId|dataPlaneId|capabilityId/);
  assert.match(dialog, /Deploy to Sandbox<\/button>/);
  assert.match(dialog, /DEV, QA, PRE and PROD are deployed by the Git Actions workflow/);
  // The Sandbox takes values from non-production profiles only.
  assert.match(dialog, /sandboxProfiles: string\[\] = environments\.filter\(\(name: string\) => studioEnvironmentEnabled\(name\)\)/);
  const deploy = main.slice(main.indexOf("const deployDeploymentPackage"), main.indexOf("const openExecutionSetup"));
  assert.match(deploy, /environment: settings\.sandboxProfile/);
  assert.doesNotMatch(deploy, /credential|teamId|dataPlaneId/);
});
