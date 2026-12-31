// Undo history, storage writes, canvas selection, copying between projects and error texts of Studio.
import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}.ts`);
const { ProjectHistory, sameContent, HISTORY_LIMIT } = await load("projectHistory");
const { ProjectWriter, DelayedWrite } = await load("projectWriter");
const { arrowStep, connectedActivities, joinLoop, loopAt, movedTogether, toggledSelection } = await load("activitySelection");
const { taskTabsAfterRestore } = await load("taskEditors");
const { errorText } = await load("apiError");
const { pasteInto, pasteSource } = await load("explorerItems");
const { projectReferences } = await load("projectSearch");
const { propertyUsage } = await load("propertyUsage");
const { unusedItems } = await load("unusedItems");

const project = (name, task = "A") => ({ name, active_task_id: task, tasks: [{ id: "A" }, { id: "B" }] });

test("content is compared the way it is stored", () => {
  assert.ok(sameContent({ a: 1, process: undefined }, { a: 1 }));
  assert.ok(sameContent({ a: 1 }, { process: undefined, a: 1 }));
  assert.ok(sameContent({ a: [1, { b: null }], c: "x" }, { c: "x", a: [1, { b: null }] }));
  for (const [left, right] of [[{ a: 1 }, { a: 2 }], [{ a: 1 }, {}], [{}, { a: 1 }], [{ a: undefined }, { b: 1 }], [[1], [1, 2]], [[], {}], [null, {}], [0, false], ["", null]])
    assert.ok(!sameContent(left, right), JSON.stringify([left, right]));
  assert.ok(!sameContent(JSON.parse('{"__proto__":1}'), {}), "an own key named like a built-in one");
});

test("undo and redo walk through the changes in order", () => {
  const history = new ProjectHistory(project("one"));
  for (const name of ["two", "three"]) { const next = project(name); assert.ok(history.observe(next)); history.commit(next); }
  assert.equal(history.undo().name, "two");
  assert.equal(history.undo().name, "one");
  assert.equal(history.undo(), undefined);
  assert.equal(history.redo().name, "two");
  const other = project("other");
  history.observe(other); history.commit(other);
  assert.equal(history.redo(), undefined, "a new change ends the redo list");
  assert.equal(history.undo().name, "two");
});

test("edits made in quick succession are one step, and a restored project is no edit", () => {
  const first = project("one"), history = new ProjectHistory(first);
  history.observe(project("on")); history.observe(project("o")); history.commit(project("o"));
  assert.equal(history.past.length, 1);
  const restored = history.undo();
  assert.deepEqual(restored, first);
  assert.notEqual(restored, first, "a new object, so the screen and the autosave notice it");
  assert.equal(history.observe(restored), false);
});

test("an edit taken back at once and another open task are no undo steps", () => {
  const first = project("one"), history = new ProjectHistory(first);
  history.observe(project("two")); history.commit(project("one"));
  history.observe(project("one", "B")); history.commit(project("one", "B"));
  assert.equal(history.past.length, 0);
});

test("the history keeps a limited number of steps and copies nothing", () => {
  let current = project("0");
  const shared = current.tasks, history = new ProjectHistory(current);
  for (let i = 1; i <= HISTORY_LIMIT + 20; i++) { current = { ...current, name: String(i) }; history.observe(current); history.commit(current); }
  assert.equal(history.past.length, HISTORY_LIMIT);
  assert.ok(history.past.every(item => item.tasks === shared));
});

const server = () => {
  const calls = [];
  return { calls, send: (id, body, options) => new Promise((resolve, reject) => calls.push({ id, body, options, ok: () => resolve({ ok: true }), refuse: () => resolve({ ok: false }), fail: reject })) };
};
const settled = () => new Promise(resolve => setImmediate(resolve));

test("undoing an edit while it is being written writes the undone project too", async () => {
  const { calls, send } = server(), writer = new ProjectWriter(send, { id: "p", body: "A" });
  const write = writer.write("p", "B");
  await settled();
  assert.equal(writer.stored.body, "A");
  assert.ok(!writer.upToDate("p", "A"), "storage is about to hold B, so A has to be written again");
  assert.ok(writer.upToDate("p", "B"));
  calls[0].ok(); await write;
  assert.equal(writer.stored.body, "B");
});

test("writes go one after the other", async () => {
  const { calls, send } = server(), writer = new ProjectWriter(send, null);
  const first = writer.write("p", "A", { autosave: true }), second = writer.write("p", "B", { revision: "7" });
  await settled();
  assert.equal(calls.length, 1);
  calls[0].ok(); await first; await settled();
  assert.deepEqual(calls.map(call => [call.body, call.options]), [["A", { autosave: true }], ["B", { revision: "7" }]]);
  calls[1].ok(); await second;
  assert.equal(writer.stored.body, "B");
});

test("a refused or failed write is not taken for stored, and the next one still runs", async () => {
  const { calls, send } = server(), writer = new ProjectWriter(send, { id: "p", body: "A" });
  const refused = writer.write("p", "B"); await settled(); calls[0].refuse(); await refused;
  assert.ok(writer.upToDate("p", "A") && !writer.upToDate("p", "B"));
  const failed = writer.write("p", "C"); await settled(); calls[1].fail(new Error("offline"));
  await assert.rejects(failed, /offline/);
  assert.ok(!writer.upToDate("p", "C"));
  const last = writer.write("p", "D"); await settled(); calls[2].ok(); await last; await writer.finished();
  assert.equal(writer.stored.body, "D");
});

test("a stored version noted while a later write waits does not hide that write", async () => {
  const { calls, send } = server(), writer = new ProjectWriter(send, null);
  const write = writer.write("p", "B"); await settled();
  writer.stored = { id: "p", body: "A" };
  assert.ok(writer.upToDate("p", "B") && !writer.upToDate("p", "A"));
  calls[0].ok(); await write;
  writer.stored = { id: "p", body: "B normalized" };
  assert.ok(writer.upToDate("p", "B normalized"));
});

test("a waiting write is done at once when the tab is left, and never after a delete", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const done = [], delayed = new DelayedWrite(700);
  delayed.schedule(() => done.push("a")); delayed.schedule(() => done.push("b"));
  t.mock.timers.tick(699); assert.deepEqual(done, []);
  t.mock.timers.tick(1); assert.deepEqual(done, ["b"]);
  delayed.schedule(() => done.push("c")); delayed.flush(); delayed.flush(); t.mock.timers.tick(5000);
  assert.deepEqual(done, ["b", "c"]);
  delayed.schedule(() => done.push("d")); delayed.cancel(); delayed.flush(); t.mock.timers.tick(5000);
  assert.deepEqual(done, ["b", "c"]);
});

test("Undo opens the tab of the task it brings back", () => {
  const restored = { tasks: [{ id: "A" }, { id: "B" }], active_task_id: "B" };
  assert.deepEqual(taskTabsAfterRestore(["A"], [{ id: "A" }], restored), ["A", "B"], "deleted and brought back");
  assert.deepEqual(taskTabsAfterRestore([], [{ id: "A" }], restored), ["B"], "also when no tab is open");
  assert.deepEqual(taskTabsAfterRestore(["A"], restored.tasks, restored), ["A", "B"], "closed while another one stayed open");
  assert.deepEqual(taskTabsAfterRestore([], restored.tasks, restored), [], "all tabs closed by the user stay closed");
  const open = ["B"];
  assert.equal(taskTabsAfterRestore(open, restored.tasks, restored), open);
  assert.deepEqual(taskTabsAfterRestore(["A"], [], { tasks: [{ id: "A" }], active_task_id: "missing" }), ["A"]);
});

test("following and previous activities are found along the arrows", () => {
  const arrows = [["S", "A"], ["A", "B"], ["A", "C"], ["C", "D"], ["B", "E"], ["D", "A"], ["X", "D"]].map(([source, target]) => ({ source, target }));
  assert.deepEqual(connectedActivities(arrows, ["C"], "following").sort(), ["A", "B", "C", "D", "E"], "a circle ends");
  assert.deepEqual(connectedActivities(arrows, ["B"], "previous").sort(), ["A", "B", "C", "D", "S", "X"]);
  assert.deepEqual(connectedActivities(arrows, ["E"], "following"), ["E"]);
  assert.deepEqual(connectedActivities(arrows, [], "following"), []);
});

test("a selected activity can be taken out of the selection", () => {
  assert.deepEqual(toggledSelection(["A", "B"], "A"), ["B"]);
  assert.deepEqual(toggledSelection(["A"], "B"), ["A", "B"]);
});

test("activities moved together keep their distances at the edge of the canvas", () => {
  const start = { A: { x: 20, y: 10 }, B: { x: 120, y: 60 } };
  assert.deepEqual(movedTogether(start, -500, -30), { A: { x: 0, y: 0 }, B: { x: 100, y: 50 } });
  assert.deepEqual(movedTogether(start, 5, 7), { A: { x: 25, y: 17 }, B: { x: 125, y: 67 } });
  assert.deepEqual(movedTogether({}, 5, 5), {});
});

test("arrow keys move, other keys do not", () => {
  assert.deepEqual(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].map(key => arrowStep(key)), [[-12, 0], [12, 0], [0, -12], [0, 12]]);
  assert.deepEqual(arrowStep("ArrowRight", true), [60, 0]);
  assert.equal(arrowStep("Enter"), undefined);
});

test("a new activity joins the innermost loop it is dropped in", () => {
  const loops = [{ id: "outer", member_activity_ids: ["A"] }, { id: "inner", member_activity_ids: ["B"], parent_group_id: "outer" }];
  const boxes = { outer: { x: 0, y: 0, width: 500, height: 300 }, inner: { x: 100, y: 100, width: 200, height: 100 } };
  const depth = id => id === "inner" ? 1 : 0;
  assert.equal(loopAt(loops, boxes, depth, { x: 150, y: 150 }).id, "inner");
  assert.equal(loopAt([...loops].reverse(), boxes, depth, { x: 150, y: 150 }).id, "inner");
  assert.equal(loopAt(loops, boxes, depth, { x: 20, y: 20 }).id, "outer");
  assert.equal(loopAt(loops, boxes, depth, { x: 900, y: 20 }), undefined);
  assert.equal(loopAt(loops, {}, depth, { x: 1, y: 1 }), undefined);
  const joined = joinLoop(loops, "inner", "N");
  assert.deepEqual(joined.map(loop => loop.member_activity_ids), [["A"], ["B", "N"]]);
  assert.deepEqual(joinLoop(joined, "inner", "N"), joined);
  assert.deepEqual(loops[1].member_activity_ids, ["B"], "the loop itself is not changed");
});

test("an error answer is always readable", () => {
  assert.equal(errorText({ detail: "Not found" }, "x"), "Not found");
  assert.equal(errorText({ detail: { code: "c", message: "Changed elsewhere" } }, "x"), "Changed elsewhere");
  assert.equal(errorText({ detail: [{ loc: ["body", "limit"], msg: "Input should be a number" }, { loc: ["body"], msg: "Bad" }] }, "x"), "limit: Input should be a number; Bad");
  assert.equal(errorText({ message: "Stopped" }, "x"), "Stopped");
  for (const answer of [null, undefined, {}, { detail: null }, { detail: {} }, { detail: [] }, { detail: 5 }, "text", { detail: "  " }]) assert.equal(errorText(answer, "Fallback"), "Fallback");
});

const workspace = (id, extra = {}) => ({ id, tasks: [{ id: "t1", name: "Write-Order" }], resources: [{ id: "db", name: "Orders-DB", type: "jdbc" }, { id: "tid", name: "TID", type: "sap_tid" }],
  schemas: [{ id: "s1", name: "Order.xsd" }], properties: { local: [{ key: "db.url" }] }, ...extra });
const copied = source => ({ activities: [{ id: "A", name: "A", type: "jdbc", position: { x: 0, y: 0 }, config: { resourceId: "db", outputSchemaId: "s1", tidManagerId: "tid", dataFormatId: "s1", sql: "${properties.db.url}" } },
  { id: "B", name: "B", type: "call_task", position: { x: 0, y: 0 }, config: { taskId: "t1", inputMappings: { id: "${A.id}" } } }], transitions: [{ id: "e", source: "A", target: "B" }], groups: [], cut: true, source: pasteSource(source.id, source) });

test("activities pasted into another project use the objects with the same names there", () => {
  const from = workspace("one"), to = workspace("two", { tasks: [{ id: "other", name: "Write-Order" }], resources: [{ id: "db2", name: "Orders-DB", type: "jdbc" }, { id: "tid2", name: "TID", type: "sap_tid" }], schemas: [{ id: "s9", name: "Order.xsd" }] });
  const { value, missing } = pasteInto(copied(from), to);
  assert.deepEqual(missing, []);
  assert.deepEqual(value.activities[0].config, { resourceId: "db2", outputSchemaId: "s9", tidManagerId: "tid2", dataFormatId: "s9", sql: "${properties.db.url}" });
  assert.deepEqual(value.activities[1].config, { taskId: "other", inputMappings: { id: "${A.id}" } });
  assert.deepEqual(value.transitions, [{ id: "e", source: "A", target: "B" }]);
  assert.equal(value.cut, true);
});

test("what another project lacks is cleared and named", () => {
  const { value, missing } = pasteInto(copied(workspace("one")), workspace("two", { tasks: [], resources: [{ id: "db", name: "Orders-DB", type: "ftp" }], schemas: [], properties: { local: [] } }));
  assert.deepEqual(missing, ["connection Orders-DB", "schema Order.xsd", "connection TID", "Sub Task Write-Order", "property db.url"]);
  assert.equal(value.activities[0].config.resourceId, "", "the id means another connection here");
});

test("a paste in the same project changes nothing, and a snippet has no source", () => {
  const from = workspace("one"), clipboard = copied(from);
  assert.equal(pasteInto(clipboard, from).value, clipboard);
  const snippet = { activities: [], transitions: [] };
  assert.equal(pasteInto(snippet, from).value, snippet);
});

const large = count => ({ active_environment: "local", tasks: [{ id: "T", name: "T", kind: "subtask", transitions: [{ id: "e", source: "A0", target: "A1", condition: "${properties.p1.name} = 'x'" }],
  activities: Array.from({ length: count }, (_, i) => ({ id: `A${i}`, name: `A${i}`, type: "log", config: { resourceId: i ? "" : "r1", inputMappings: { message: `\${properties.p${i}.name}`, list: ["x", "getMinaProperty('p2.name')"] } } })) }],
  resources: [{ id: "r1", name: "R1", type: "jdbc", config: { url: "${properties.p3.name.host}" } }, { id: "r2", name: "R2", type: "jdbc", config: {} }], schemas: [], custom_functions: [],
  properties: { local: Array.from({ length: count + 1 }, (_, i) => ({ key: `p${i}.name`, value: "v" })) } });

test("find references names every place and the exact setting", () => {
  const uses = projectReferences(large(5), { kind: "property", id: "p1.name" });
  assert.deepEqual(uses.map(row => [row.name, row.detail]), [["A1", "Default/T · inputMappings.message"], ["Transition condition", "Default/T · condition"]]);
  assert.equal(projectReferences(large(12), { kind: "property", id: "p1.name" }).filter(row => row.kind === "Activity").length, 1, "p11.name is another property");
  assert.deepEqual(projectReferences(large(3), { kind: "property", id: "p3.name" }).map(row => row.name), ["R1"], "a path inside a JSON property");
  assert.deepEqual(projectReferences(large(3), { kind: "resource", id: "r1" }).map(row => row.name), ["A0"]);
});

test("looking up many targets in one project gives the same answers as one by one", () => {
  const value = large(20), rows = propertyUsage(value);
  for (const row of rows) assert.deepEqual(row.uses, projectReferences(value, { kind: "property", id: row.key }));
  assert.deepEqual(unusedItems(value).map(row => row.name).sort(), ["R2", "T", "p20.name"]);
});

test("the usage of 200 properties in 300 activities does not read each text for each property", () => {
  const value = large(300);
  let reads = 0;
  for (const activity of value.tasks[0].activities) {
    const { config } = activity;
    Object.defineProperty(activity, "config", { enumerable: true, value: new Proxy(config, { ownKeys(target) { reads++; return Reflect.ownKeys(target); } }) });
  }
  propertyUsage(value);
  assert.ok(reads <= 300 * 3, `settings were read ${reads} times`);
});

test("a sample is made for schemas with a percent sign in a reference", async () => {
  const { schemaSample } = await load("mappingSampleInput");
  assert.deepEqual(schemaSample({ definitions: { "100%": { type: "integer" }, "a/b": { type: "string" } }, type: "object",
    properties: { rate: { $ref: "#/definitions/100%" }, path: { $ref: "#/definitions/a~1b" }, spaced: { $ref: "#/definitions/a%7E1b" } } }), { rate: 1, path: "path-1", spaced: "spaced-1" });
});

test("the tenth sample record still has a real date, time stamp and UUID", async () => {
  const { schemaSample } = await load("mappingSampleInput");
  const field = format => ({ type: "string", format });
  const rows = schemaSample({ type: "array", minItems: 10, items: { type: "object", properties: { day: field("date"), at: field("date-time"), id: field("uuid") } } });
  assert.equal(rows.length, 10);
  assert.deepEqual(rows[0], { day: "2026-01-01", at: "2026-01-01T10:00:00Z", id: "00000000-0000-4000-8000-000000000001" });
  assert.deepEqual(rows[9], { day: "2026-01-10", at: "2026-01-10T10:00:00Z", id: "00000000-0000-4000-8000-000000000010" });
});

test("sample lists and numbers stay within the limits of the schema", async () => {
  const { schemaSample } = await load("mappingSampleInput");
  const length = limits => schemaSample({ type: "array", items: { type: "string" }, ...limits }).length;
  assert.deepEqual([length({}), length({ maxItems: 1 }), length({ minItems: 3 }), length({ minItems: 3, maxItems: 3 }), length({ maxItems: 5 }), length({ minItems: 500 })], [2, 1, 3, 3, 2, 10]);
  for (const [schema, expected] of [[{ minimum: 0, exclusiveMaximum: 1 }, 0], [{ exclusiveMaximum: 1 }, 0], [{ exclusiveMinimum: 0, exclusiveMaximum: 1 }, 0.5],
    [{ minimum: 5, maximum: 9 }, 5], [{ maximum: 0 }, 0], [{ exclusiveMaximum: 10 }, 1], [{ multipleOf: 5, exclusiveMaximum: 5 }, 0]])
    assert.equal(schemaSample({ type: "number", ...schema }), expected, JSON.stringify(schema));
  assert.equal(schemaSample({ type: "integer", minimum: 0, exclusiveMaximum: 1 }), 0);
});

test("the schema designer opens a schema whose enum is not a list", async () => {
  const { JsonModel } = await load("xsd-studio/jsonModel");
  for (const value of ["A", null, { a: 1 }, 3]) {
    const model = new JsonModel(JSON.stringify({ type: "object", properties: { state: { type: "string", enum: value } } }));
    const info = model.info('["properties","state"]');
    assert.equal(info.name, "state");
    assert.equal(info.facets.enum, undefined);
  }
});

test("an XSD target keeps its fields when a file name holds a percent sign", async () => {
  const { DOMParser: XmlParser } = await import("@xmldom/xmldom");
  const element = Object.getPrototypeOf(new XmlParser().parseFromString("<a/>", "application/xml").documentElement);
  if (!("children" in element)) Object.defineProperty(element, "children", { configurable: true, get() { return Array.from(this.childNodes).filter(node => node.nodeType === 1); } });
  const before = globalThis.DOMParser;
  globalThis.DOMParser = class { parseFromString(text, type) {
    const doc = new XmlParser({ errorHandler: () => {} }).parseFromString(text, type);
    doc.querySelector = () => null;
    return doc;
  } };
  try {
    const { transformSchemaFields } = await vite.ssrLoadModule("/src/ActivityEditor.tsx");
    const xs = body => `<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">${body}</xs:schema>`;
    const target = location => ({ targetSchemaText: xs(`<xs:include schemaLocation="${location}"/><xs:element name="Order"><xs:complexType><xs:sequence><xs:element name="Id" type="xs:string"/></xs:sequence></xs:complexType></xs:element>`) });
    const names = config => transformSchemaFields(config).map(field => field.name);
    const expected = names({ ...target("types.xsd"), schemaDocuments: [{ name: "types.xsd", content: xs("") }] });
    assert.ok(expected.includes("Id"), "the plain case works");
    assert.deepEqual(names({ ...target("types.xsd"), schemaDocuments: [{ name: "types.xsd", content: xs("") }, { name: "discount 100%.xsd", content: xs("") }] }), expected);
    assert.deepEqual(names({ ...target("discount 100%.xsd"), schemaDocuments: [{ name: "discount 100%.xsd", content: xs("") }] }), expected);
  } finally { globalThis.DOMParser = before; }
});

test("windows can be moved by touch, and choosing another version clears the last error", async () => {
  const { readFile } = await import("node:fs/promises");
  const text = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");
  assert.match(await text("modal-layer.css"), /\.viewport-modal-layer > \* > header:first-child \{ touch-action: none; \}/);
  assert.match(await text("ProjectVersionsDialog.tsx"), /setDetail\(undefined\); setEarlier\(undefined\); setError\(""\);/);
});
