import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const readSource = name => readFile(new URL(`../src/${name}.ts`, import.meta.url), "utf8");
const sources = await Promise.all([readSource("aiRequestErrors"), readSource("aiDeveloper")]);
const code = ts.transpileModule(sources.join("\n").replace(/^import .*$/gm, ""), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const {
  developerReducer, initialDeveloperState, developerTimeline, developerErrorMessage, developerRequestBody,
  terminalJobStatus, pollDelay, outcomeLabel,
} = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

const event = (seq, step, status, title, extra = {}) => ({ seq, step, status, title, atMs: seq * 10, ...extra });
const view = (events, status = "running", extra = {}) => ({
  jobId: "job-1", status, step: events.at(-1)?.step ?? "plan", iteration: 0, elapsedMs: 120,
  events, lastSeq: events.at(-1)?.seq ?? 0, ...extra,
});

test("the reducer merges incremental polls without duplicating events", () => {
  let state = developerReducer(initialDeveloperState, { type: "start" });
  assert.equal(state.phase, "starting");
  state = developerReducer(state, { type: "started", jobId: "job-1" });
  assert.equal(state.phase, "running");
  const first = [event(1, "plan", "started", "Reading"), event(2, "plan", "completed", "Planned")];
  state = developerReducer(state, { type: "progress", view: view(first) });
  // A repeated or overlapping poll must not duplicate events.
  state = developerReducer(state, { type: "progress", view: view([first[1], event(3, "build", "started", "Building")]) });
  assert.deepEqual(state.events.map(item => item.seq), [1, 2, 3]);
  assert.equal(state.lastSeq, 3);
  // A poll for another job is ignored.
  const stale = developerReducer(state, { type: "progress", view: { ...view([event(9, "deliver", "completed", "x")], "completed"), jobId: "old" } });
  assert.equal(stale, state);
  const result = { status: "verified", draft: true, proposal: { scope: "project" }, report: {} };
  state = developerReducer(state, { type: "progress", view: view([event(4, "deliver", "completed", "Delivered")], "completed", { result }) });
  assert.equal(state.phase, "done");
  assert.equal(state.result, result);
  assert.deepEqual(developerReducer(state, { type: "reset" }), initialDeveloperState);
});

test("stop, cancellation and failures are reflected in the phase", () => {
  let state = developerReducer(developerReducer(initialDeveloperState, { type: "start" }), { type: "started", jobId: "job-1" });
  state = developerReducer(state, { type: "stop" });
  assert.equal(state.phase, "stopping");
  // Further progress keeps the stopping phase until the job reaches a terminal state.
  state = developerReducer(state, { type: "progress", view: view([event(1, "build", "started", "Building")], "cancelling") });
  assert.equal(state.phase, "stopping");
  state = developerReducer(state, { type: "progress", view: view([event(2, "build", "cancelled", "Stopped")], "cancelled") });
  assert.equal(state.phase, "done");
  assert.equal(state.status, "cancelled");
  const failed = developerReducer(developerReducer(initialDeveloperState, { type: "started", jobId: "job-1" }),
    { type: "progress", view: view([], "failed", { error: "Provider unavailable" }) });
  assert.equal(failed.error, "Provider unavailable");
  assert.equal(developerReducer(initialDeveloperState, { type: "stop" }), initialDeveloperState);
  assert.equal(developerReducer(initialDeveloperState, { type: "error", message: "boom" }).error, "boom");
  assert.ok(terminalJobStatus("completed") && terminalJobStatus("failed") && terminalJobStatus("cancelled"));
  assert.ok(!terminalJobStatus("running") && !terminalJobStatus("cancelling"));
});

test("the timeline shows Plan, Build, Verify and Repair per iteration, then Deliver", () => {
  const failures = [{ id: "missing-field:a", kind: "missing-field", severity: "error", fault: "topic is required", task: "Router", activity: "Kafka" }];
  const repairs = [{ failure: "missing-field:a", strategy: "requirement-setting", change: "Set topic" }];
  const events = [
    event(1, "plan", "started", "Reading"), event(2, "plan", "completed", "Planned"),
    event(3, "build", "started", "Building"), event(4, "build", "completed", "Built"),
    event(5, "verify", "started", "Iteration 1", { iteration: 1 }),
    event(6, "verify", "failed", "1 failure", { iteration: 1, failures, tests: { total: 4, passed: 4, failed: 0, complete: true } }),
    event(7, "repair", "started", "Repair 1", { iteration: 1 }),
    event(8, "repair", "completed", "Applied 1", { iteration: 1, repairs }),
    event(9, "verify", "started", "Iteration 2", { iteration: 2 }),
  ];
  let timeline = developerTimeline(events, "running");
  assert.deepEqual(timeline.map(step => step.label), ["Plan", "Build", "Verify 1", "Repair 1", "Verify 2", "Deliver"]);
  assert.deepEqual(timeline.map(step => step.status), ["done", "done", "failed", "done", "running", "pending"]);
  assert.equal(timeline[2].failures[0].fault, "topic is required");
  assert.equal(timeline[2].tests.passed, 4);
  assert.equal(timeline[3].repairs[0].strategy, "requirement-setting");
  timeline = developerTimeline([...events, event(10, "verify", "completed", "Green", { iteration: 2 }),
    event(11, "deliver", "completed", "Delivered", { outcome: "verified" })], "completed");
  assert.deepEqual(timeline.map(step => step.status), ["done", "done", "failed", "done", "done", "done"]);
});

test("the timeline closes open steps when a run is cancelled or needs input", () => {
  const cancelled = developerTimeline([event(1, "plan", "completed", "Planned"), event(2, "build", "started", "Building")], "cancelled");
  assert.deepEqual(cancelled.map(step => [step.label, step.status]), [["Plan", "done"], ["Build", "cancelled"], ["Deliver", "skipped"]]);
  const blocked = developerTimeline([event(1, "plan", "completed", "Planned"), event(2, "deliver", "completed", "Stopped · needs input")], "completed");
  assert.deepEqual(blocked.map(step => [step.label, step.status]), [["Plan", "done"], ["Build", "skipped"], ["Deliver", "done"]]);
  const improve = developerTimeline([event(1, "verify", "completed", "Existing tests: 2 of 2 passed")], "running");
  assert.deepEqual(improve.map(step => step.label), ["Plan", "Existing tests", "Build", "Deliver"]);
  assert.equal(developerTimeline([], "").length, 3);
});

test("request errors become actionable messages", () => {
  assert.match(developerErrorMessage(429, { detail: "2 autonomous developer runs are already active." }, "x"), /already active/);
  assert.match(developerErrorMessage(429, null, "x"), /Too many/);
  assert.match(developerErrorMessage(404, null, "x"), /expired/);
  assert.equal(developerErrorMessage(422, { detail: [{ loc: ["body", "requirement"], msg: "too short" }] }, "x"),
    "The request was rejected: requirement: too short.");
  assert.match(developerErrorMessage(502, null, "Could not start."), /did not respond/);
  assert.equal(developerErrorMessage(500, "<html>", "Could not start."), "Could not start. (HTTP 500)");
});

test("request bodies select new or improve mode from the dialog scope", () => {
  assert.deepEqual(developerRequestBody("new", "  Receive orders.  ", { inputs: { design_assets: [] } }),
    { requirement: "Receive orders.", design_assets: [], mode: "new" });
  const project = { id: "p" };
  assert.deepEqual(developerRequestBody("task", "Change it", { project, projectId: "p", taskId: "t1" }),
    { requirement: "Change it", mode: "improve", change: "replace_task", project, project_id: "p", target_task_id: "t1" });
  assert.equal(developerRequestBody("append", "x", { project }).change, "append");
  assert.equal(developerRequestBody("project", "x", { project }).change, "replace_project");
  assert.equal(developerRequestBody("append", "x", { project, taskId: "t1" }).target_task_id, undefined);
});

test("polling backs off and outcomes have labels", () => {
  assert.equal(pollDelay(0), 250);
  assert.ok(pollDelay(20) > pollDelay(0) && pollDelay(100) > pollDelay(20));
  assert.equal(outcomeLabel["partially verified"], "Partially verified");
});
