import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true }, appType: "custom", logLevel: "silent" });
const load = name => vite.ssrLoadModule(`/src/${name}`);
const { taskCallers, defaultCallTarget, recursiveCalls } = await load("taskCalls.ts");
const { explorerMatcher, moveExplorerItem, pasteSource, relinkPasted } = await load("explorerItems.ts");
const { duplicateHttpRoutes } = await load("httpRoutes.ts");
const { idleTransitions, transitionEndProblem } = await load("canvasWires.ts");
const { explorerRow } = await load("ExplorerTools.tsx");
test.after(() => vite.close());

const call = target => ({ id: `call-${target}`, name: `Call ${target}`, type: "call_task", config: { taskId: target } });
const task = (id, targets = [], extra = {}) => ({ id, name: id.toUpperCase(), kind: "subtask", activities: targets.map(call), transitions: [], ...extra });

test("a new Call Sub Task never points at its own task or closes a circle", () => {
  assert.equal(defaultCallTarget([task("a"), task("b")], "a"), "b");
  assert.equal(defaultCallTarget([task("a")], "a"), "");
  assert.equal(defaultCallTarget([task("a", ["x"]), task("b", ["a"]), task("x")], "a"), "x", "b already calls a");
  assert.equal(defaultCallTarget([task("s", [], { kind: "starter" }), task("lib", [], { library_origin: { public: false } })], "s"), "");
});

test("calls that lead back to the same task are found, and callers are listed", () => {
  const tasks = [task("a", ["b"]), task("b", ["c"]), task("c", ["a"]), task("d", ["d", "e"]), task("e")];
  assert.deepEqual(recursiveCalls(tasks).map(item => [item.taskId, item.target]), [["a", "B"], ["b", "C"], ["c", "A"], ["d", "D"]]);
  assert.deepEqual(taskCallers(tasks, "e").map(item => item.task.id), ["d"]);
});

test("the explorer filter needs every word, in any order", () => {
  assert.equal(explorerMatcher("  "), undefined);
  const matches = explorerMatcher("order val");
  assert.ok(matches("ValidateOrder", "Orders/Checks"));
  assert.ok(!matches("BillOrder", undefined));
});

test("an item moves to another package unless the name is taken there", () => {
  const project = { tasks: [task("a", [], { name: "Same", package_path: "One" }), task("b", [], { name: "Same", package_path: "Two" })], resources: [], schemas: [] };
  assert.ok(moveExplorerItem(project, "tasks", "a", "Two").error);
  const moved = moveExplorerItem(project, "tasks", "a", "Three");
  assert.equal(moved.error, "");
  assert.equal(moved.project.tasks[0].package_path, "Three");
  assert.deepEqual(moved.project.object_packages.tasks, ["Three"]);
  assert.equal(moveExplorerItem(project, "tasks", "a", "One").project, project);
});

test("a task pasted into another project is linked again by name", () => {
  const from = { tasks: [task("t1", [], { name: "Child" })], resources: [{ id: "r1", name: "Web", type: "http" }, { id: "r2", name: "Bus", type: "kafka" }], schemas: [] };
  const to = { tasks: [task("t9", [], { name: "child", type: undefined })], resources: [{ id: "r9", name: "web", type: "http" }, { id: "r8", name: "Bus", type: "jms" }], schemas: [] };
  const result = relinkPasted({ steps: [{ resourceId: "r1", taskId: "t1", text: "r1" }, { resourceId: "r2" }, { resourceId: "${properties.x}" }] }, pasteSource("p", from), to);
  assert.deepEqual(result.value.steps, [{ resourceId: "r9", taskId: "t9", text: "r1" }, { resourceId: "" }, { resourceId: "${properties.x}" }]);
  assert.deepEqual(result.missing, ["connection Bus"]);
});

test("two starters on one port, path and method are reported", () => {
  const starter = (id, path, methods = "POST") => ({ id, name: id, activities: [{ id: `${id}-in`, name: `${id} in`, type: "rest", config: { operation: "receiver", path, methods, resourceId: "web" } }] });
  const found = duplicateHttpRoutes([starter("a", "/x/{id}", "GET,POST"), starter("b", "x/{key}/"), starter("c", "/x/{id}", "PUT")],
    [{ id: "web", config: { host: "localhost", port: 8080 } }], value => value);
  assert.deepEqual(found.map(item => [item.taskId, item.method, item.previous]), [["b", "POST", "a in in a"]]);
});

const nodes = [["start", "start"], ["a", "basic"], ["b", "basic"], ["catch", "catch"], ["end", "end"]].map(([id, type]) => ({ id, name: id, type }));
const line = (source, target, type) => ({ id: `${source}-${target}`, source, target, type });

test("either end of an arrow can move, and a refusal says why", () => {
  const edges = [line("start", "a"), line("a", "b"), line("b", "end")];
  const problem = (id, endpoint, target) => transitionEndProblem(edges, nodes, id, endpoint, target);
  assert.equal(problem("a-b", "source", "start"), "");
  assert.equal(problem("a-b", "target", "end"), "");
  assert.equal(problem("a-b", "source", "a"), "", "dropped where it was");
  assert.match(problem("a-b", "source", "b"), /two different/);
  assert.match(problem("b-end", "target", "catch"), /Catch/);
  assert.match(problem("a-b", "source", "end"), /last activity of the task/);
  assert.match(transitionEndProblem([line("start", "a"), line("b", "a")], nodes, "b-a", "source", "start"), /already connected/);
});

test("transitions that never run are explained", () => {
  const idle = (...edges) => [...idleTransitions(edges, nodes).keys()];
  assert.deepEqual(idle(line("a", "b", "success_condition"), line("a", "end", "success_no_match"), line("a", "catch", "error")), []);
  assert.deepEqual(idle(line("a", "b", "success_no_match")), [], "a lone Otherwise runs like Success");
  assert.deepEqual(idle(line("a", "b"), line("a", "end", "success_no_match")), ["a-end"]);
  assert.deepEqual(idle(line("a", "b", "error"), line("a", "end", "error")), ["a-end"]);
  assert.deepEqual(idle(line("end", "a"), line("end", "b", "error")), ["end-a"]);
  const reply = [...nodes, { id: "reply", name: "reply", type: "http_response" }];
  assert.equal(idleTransitions([line("reply", "end")], reply).size, 0, "drawing HTTP Send Response to End is harmless");
});

test("explorer rows say which item and folder they stand for", () => {
  assert.deepEqual(explorerRow({ dataset: { navigationKey: '["task","t1"]', explorerPackage: "Orders" } }), { item: { type: "task", id: "t1" }, target: { root: "tasks", path: "Orders" } });
  assert.deepEqual(explorerRow({ dataset: { navigationKey: '["package","tasks","Orders"]' } }), { target: { root: "tasks", path: "Orders" } });
  assert.deepEqual(explorerRow({ dataset: { navigationKey: "project" } }), {});
});

test("the ends of a selected arrow are drawn above the activities", async () => {
  const source = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(source, /className="wire-ends"/);
  assert.match(source, /transitionEndProblem\(edges, nodes, edgeId, endpoint, nodeId, /);
});

test("Studio messages are shown, and entries of a job stay in the console", async () => {
  const { latestNotice } = await load("studioNotices.ts");
  const refusal = { level: "WARN", message: "These two activities are already connected." };
  assert.equal(latestNotice([refusal]), refusal);
  assert.equal(latestNotice([{ level: "INFO", kind: "runtime", message: "Starting" }, refusal]), refusal);
  assert.equal(latestNotice([refusal, { level: "INFO", kind: "activity", message: "Activity started" }]), undefined);
  assert.equal(latestNotice([{ level: "ERROR", message: "x", time: "2026-01-01" }]), undefined);
  assert.equal(latestNotice([]), undefined);
});