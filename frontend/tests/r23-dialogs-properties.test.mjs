// Movable pop-up windows with a clear Studio behind them, and checks of the properties sent to a Sub Task.
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const read = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");
const { reachableOffset } = await load("dialogDrag.ts");
const { receivedProperties, receivedPropertyNames, readProperties } = await load("callProperties.ts");
const { reviewProject } = await load("projectReview.ts");

test("a window follows the mouse but its title bar never leaves the screen", () => {
  const box = { left: 200, top: 100, width: 600, height: 400 }, at = (x, y, use = box) => reachableOffset(x, y, use, 40, 1000, 700);
  assert.deepEqual(at(50, -30), { x: 50, y: -30 });
  assert.deepEqual(at(-9999, -9999), { x: 96 - 800, y: -100 });
  assert.deepEqual(at(9999, 9999), { x: 1000 - 96 - 200, y: 700 - 40 - 100 });
  // A window that fills the screen can still be pushed aside; one narrower than the grip stays whole.
  assert.deepEqual(at(400, 300, { left: 12, top: 12, width: 976, height: 676 }), { x: 400, y: 300 });
  // After the Studio window became smaller, all of the window is brought back when it fits.
  assert.deepEqual(reachableOffset(500, 500, box, 40, 1000, 700, true), { x: 200, y: 200 });
  assert.deepEqual(reachableOffset(-500, -500, box, 40, 1000, 700, true), { x: -200, y: -100 });
  assert.equal(reachableOffset(0, 900, box, 40, 1000, 300, true).y, 160);
  assert.equal(at(9999, 0, { left: 0, top: 0, width: 50, height: 50 }).x, 950);
});

test("every pop-up layer is clear, movable and leaves nothing dimmed", async () => {
  assert.match(await read("ModalLayer.tsx"), /const stopDrag = enableDialogDrag\(root\);[\s\S]*return \(\) => \{\s*stopDrag\(\);/);
  const layer = (await read("modal-layer.css")).match(/\.viewport-modal-layer \{[^}]*\}/)[0];
  assert.match(layer, /background: transparent !important/);
  assert.match(layer, /backdrop-filter: none !important/);
  for (const name of (await readdir(new URL("../src/", import.meta.url))).filter(file => file.endsWith(".css"))) {
    const css = await read(name);
    for (const [, rule] of css.matchAll(/::backdrop\s*\{([^}]*)\}/g)) assert.match(rule, /background: transparent/, name);
    assert.doesNotMatch(css, /\.modal-backdrop\s*\{[^}]*background:[^;}]*!important/, name);
  }
});

const step = (id, type = "log", config = {}) => ({ id, name: id, type, config });
const task = (id, kind, ...activities) => ({ id, name: id, kind, activities, groups: [],
  transitions: activities.slice(1).map((item, index) => ({ id: `t${index}`, source: activities[index].id, target: item.id, type: "success" })) });
const call = (target, inputMappings, extra = {}) => step("Call", "call_task", { taskId: target, inputMappings, ...extra });
const child = (message, id = "Child") => task(id, "subtask", step("Start", "start"), step("Log", "log", { inputMappings: { message } }), step("End", "end"));
const main = (...calls) => task("Main", "starter", step("Tick", "timer"), ...calls);

test("properties are found however the call names its Sub Task, and when they are passed on whole", () => {
  const sub = { ...child("x"), id: "sub-1", name: "Billing-Task", package_path: "Orders" };
  for (const target of ["sub-1", "Billing-Task", "billing-task", "Orders/Billing-Task"])
    assert.deepEqual(receivedPropertyNames(sub, [main(call(target, { "$properties.0.name": '"orderId"' })), sub]), ["orderId"], target);
  const inner = child("x", "Inner"), middle = task("Middle", "subtask", step("Start", "start"), call("Inner", { $properties: "${context.properties}" }));
  const tasks = [main(call("Middle", { "$properties.0.name": '"key"' })), middle, inner];
  assert.deepEqual(receivedProperties(inner, tasks), { names: ["key"], calls: 1, complete: true });
  const loop = task("Loop", "subtask", step("Start", "start"), call("Loop", { $properties: "${context.properties}", "$properties.0.name": '"own"' }));
  assert.deepEqual(receivedPropertyNames(loop, [loop]), ["own"]);
  assert.equal(receivedProperties(inner, [main(call("Inner", { "$properties.0.name": "${Tick.now}" })), inner]).complete, false);
});

test("reads with a fallback are optional and scripts can read anything", () => {
  assert.deepEqual(readProperties({ a: "${context.properties.id}", b: ["coalesce(${context.properties.region}, 'EU')"] }), { names: ["id"], optional: ["region"], whole: false });
  assert.equal(readProperties({ code: "context['properties']['id']" }).whole, true);
  assert.equal(readProperties({ $properties: "${context.properties}" }).whole, true);
});

const rules = { validate: () => [], activityFields: () => [], missingFields: () => [], connectionFields: () => [] };
const review = (...tasks) => reviewProject({ id: "p", name: "P", active_environment: "local", tasks, resources: [], schemas: [], properties: { local: [] } }, rules).findings;
const UNSENT = "Properties that no caller sends", UNREAD = "Properties that the Sub Task does not read";
const titled = (findings, title) => findings.filter(item => item.title === title);

test("MINA Review finds properties that are read but not sent, and sent but not read", () => {
  const findings = review(main(call("Child", { "$properties.0.name": '"orderId"', "$properties.1.name": '"region"' })), child("concat(${context.properties.oderId}, ${context.properties.region})"));
  assert.match(titled(findings, UNSENT)[0].message, /reads oderId from \$\{context\.properties\}/);
  assert.equal(titled(findings, UNSENT)[0].level, "check");
  assert.match(titled(findings, UNREAD)[0].message, /^orderId is sent to Child/);
  assert.deepEqual(titled(findings, UNREAD)[0].location, { kind: "inputMapping", taskId: "Main", activityId: "Call" });
});

test("MINA Review stays quiet when the properties agree or cannot be known", () => {
  const quiet = [
    [main(call("Child", { "$properties.0.name": '"order"' })), child("${context.properties.order.id}")],
    [main(call("Child", { "$properties.0.name": "${Tick.name}" })), child("${context.properties.id}")],
    [main(call("Child", {})), child("coalesce(${context.properties.id}, 'none')")],
    [main(call("Child", { $properties: "${Tick}" })), child("${context.properties.id}")],
    [main(call("Child", {})), child("x")],
    [child("${context.properties.id}")], // not called inside this project: another application may send it
  ];
  for (const tasks of quiet) assert.deepEqual(review(...tasks).filter(item => [UNSENT, UNREAD].includes(item.title)), [], JSON.stringify(tasks[0].activities.at(-1)));
  assert.equal(titled(review(main(step("Log", "log", { message: "${context.properties.id}" }))), UNSENT).length, 1, "a Starter Task has no caller");
});

test("unit tests can send properties, by hand and when a run is recorded", async () => {
  const { default: Editor } = await load("MypyUnitSuiteEditor.tsx"), { default: Builder } = await load("MypyUnitTestTools.tsx");
  const suite = { cases: [{ name: "a", task: "Child", input: {}, taskProperties: { orderId: "SO-1" } }] };
  const html = renderToStaticMarkup(React.createElement(Editor, { suite, tasks: [child("x")], taskId: "Child", change() {} }));
  assert.match(html, /Properties from the caller \(optional\)/);
  assert.match(html, /Properties from the caller \(optional\)<\/label>(?:(?!<label).)*Edit fields \(1\)/);
  const odd = renderToStaticMarkup(React.createElement(Editor, { suite: { cases: [{ task: "Child", taskProperties: [1] }] }, tasks: [child("x")], taskId: "Child", change() {} }));
  assert.doesNotMatch(odd, /Properties from the caller/, "a value the editor cannot show is not replaced");
  const tools = renderToStaticMarkup(React.createElement(Builder, { tasks: [child("x")], taskId: "Child", environment: "local", request() {}, add() {}, lastRun: { taskId: "Child", input: {}, taskProperties: { orderId: "SO-2" } } }));
  assert.match(tools, /Properties from the caller \(JSON object, optional\)[\s\S]*SO-2/);
});
