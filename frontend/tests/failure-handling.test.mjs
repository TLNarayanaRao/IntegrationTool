import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true }, appType: "custom", logLevel: "silent" });
const { failureHandling } = await vite.ssrLoadModule("/src/failureHandling.ts");
const { csvText } = await vite.ssrLoadModule("/src/csvDownload.ts");
test.after(() => vite.close());

const http = (id, config = {}) => ({ id, name: id, type: "http", config: { operation: "send_request", ...config } });
const end = { id: "end", name: "End", type: "end", config: {} };
const caught = (id, config = {}) => ({ id, name: id, type: "catch", config });
const line = (source, target, type = "success") => ({ id: `${source}-${target}`, source, target, type });
const task = (activities, transitions = [], extra = {}) => ({ id: "t", name: "Send", kind: "starter", activities, transitions, ...extra });
const report = (tasks, extra = {}) => failureHandling({ tasks: [tasks].flat(), resources: [], properties: { local: [] }, active_environment: "local", ...extra });
const state = (...parameters) => report(task(...parameters)).map(row => [row.activity, row.state]);

test("every way to handle a failure is recognised, in the order of the runtime", () => {
  assert.deepEqual(state([http("call"), end], [line("call", "end")]), [["call", "unhandled"]]);
  assert.deepEqual(state([http("call"), end], [line("call", "end", "error")]), [["call", "handled"]]);
  assert.deepEqual(state([http("call"), caught("all")]), [["call", "handled"]]);
  assert.deepEqual(state([http("call", { errorPolicy: { action: "ignore" } }), caught("all")]), [["call", "hidden"]]);
  assert.deepEqual(state([http("call", { errorPolicy: { action: "continue" } })]), [["call", "hidden"]]);
  const [row] = report(task([http("call"), caught("one", { errorType: "TIMEOUT" }), caught("two", { errorCode: "503" })]));
  assert.deepEqual([row.state, row.outcome], ["partial", "Only TIMEOUT, 503 is handled. Any other failure ends the job"]);
});

test("a call after a Catch is not caught by that Catch again", () => {
  assert.deepEqual(state([http("call"), caught("all"), http("tell"), end], [line("call", "end"), line("all", "tell"), line("tell", "end")]),
    [["tell", "unhandled"], ["call", "handled"]]);
  assert.deepEqual(state([http("call"), caught("all"), http("both")], [line("call", "both"), line("all", "both")]),
    [["call", "handled"], ["both", "handled"]], "a step the normal path reaches too can still be caught");
});

test("loop handlers and retries are read", () => {
  const group = (config, type = "scope") => ({ groups: [{ id: "g", name: "Guard", type, config, member_activity_ids: ["call"] }] });
  assert.deepEqual(state([http("call")], [], group({ faultHandlers: [{ types: [], action: "continue" }] })), [["call", "handled"]]);
  assert.deepEqual(state([http("call")], [], group({ faultHandlers: [{ types: ["A"], action: "continue" }] })), [["call", "partial"]]);
  assert.deepEqual(state([http("call")], [], group({ faultHandlers: [{ types: [], action: "propagate" }, { types: [], action: "continue" }] })), [["call", "unhandled"]]);
  const retries = (config, properties = []) => report(task([http("call", config)]), { properties: { local: properties } })[0].retries;
  assert.equal(retries({}), "None");
  assert.equal(retries({ advanced: { retryEnabled: true, retryCount: 1 } }), "1 retry");
  assert.equal(retries({}, [{ key: "advanced.retryEnabled", value: true }, { key: "advanced.retryCount", value: 4 }]), "4 retries");
  assert.equal(retries({ advanced: { retryEnabled: "${input.again}" } }), "Set by an expression");
  assert.equal(report(task([http("call")], [], group({}, "repeat_on_error")))[0].retries, "loop Guard repeats it");
});

test("a Subtask's failure is followed to every task that calls it", () => {
  const sub = { id: "s", name: "Post", kind: "subtask", package_path: "Lib", activities: [http("call")], transitions: [] };
  const caller = (id, extra = []) => ({ ...task([{ id: "go", name: "Go", type: "call_task", config: { taskId: "s" } }, ...extra]), id, name: id });
  assert.equal(report(sub)[0].outcome, "Returned to the calling task");
  assert.deepEqual(report([sub, caller("A", [caught("all")])]).map(row => [row.state, row.outcome]), [["handled", "Handled by the calling task Default/A"]]);
  assert.deepEqual(report([sub, caller("A", [caught("all")]), caller("B")]).map(row => [row.state, row.outcome]), [["unhandled", "Not handled by the calling task Default/B"]]);
  const some = { ...sub, activities: [http("call"), caught("one", { errorType: "TIMEOUT" })] };
  assert.equal(report([some, caller("A")])[0].state, "partial");
  assert.deepEqual(report([some, caller("A", [caught("all")])]).map(row => [row.state, row.outcome]),
    [["handled", "TIMEOUT is handled here. Any other failure: Handled by the calling task Default/A"]], "the caller gets what the Subtask does not handle");
  const self = { ...sub, activities: [http("call"), { id: "again", name: "Again", type: "call_task", config: { taskId: "s" } }] };
  assert.equal(report(self)[0].state, "unhandled", "a Subtask that calls itself ends the search");
});

test("only calls to other systems are listed, without starters and library tasks", () => {
  const resources = [{ id: "q", name: "Queue", type: "amqp" }];
  const activities = [{ id: "get", name: "Get", type: "amqp", config: { resourceId: "q", operation: "receive" } },
    { id: "ack", name: "Ack", type: "amqp", config: { resourceId: "q", operation: "confirm" } }, { id: "log", name: "Log", type: "log", config: {} }];
  const rows = report([task(activities, [line("get", "ack"), line("ack", "log")]), { ...task([http("call")]), id: "l", library_origin: { alias: "x" } }], { resources });
  assert.deepEqual(rows.map(row => [row.activity, row.connection]), [["Ack", "Queue"]]);
});

test("the CSV file cannot run a formula, and the dialog uses the viewport-safe layer", async () => {
  assert.equal(csvText([["=1+1", 'a"b'], [2, "-x"]]), '"\'=1+1","a""b"\r\n"2","\'-x"\r\n');
  const dialog = await readFile(new URL("../src/FailureHandlingDialog.tsx", import.meta.url), "utf8");
  assert.match(dialog, /<ModalLayer onEscape=\{onClose\}>/);
});
