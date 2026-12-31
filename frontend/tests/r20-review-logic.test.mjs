// MINA Review and its properties part: what must be found, and what must not be.
import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent" });
test.after(() => vite.close());
const { reviewProject, reviewGroups, reviewVerdict, reviewSize } = await vite.ssrLoadModule("/src/projectReview.ts");
const { studioEnvironmentEnabled } = await vite.ssrLoadModule("/src/studioObjectName.ts");

const fields = [{ key: "url", label: "URL" }, { key: "password", label: "Password", password: true }, { key: "proxy", label: "Proxy" }, { key: "verifyTls", label: "Verify" },
  { key: "keyFile", label: "Key file", when: config => config.tls === "true" }];
const rules = { validate: () => [], activityFields: () => [], missingFields: item => String(item.config.url ?? "").trim() ? [] : ["URL"], connectionFields: () => fields };
const property = (key, value = "v", data_type = "string") => ({ key, value, data_type });
const step = (id, type = "log", config = {}) => ({ id, name: id, type, config });
const line = (source, target, type = "success", extra = {}) => ({ id: `${source}-${target}-${type}`, source, target, type, ...extra });
const start = step("Start", "start"), end = step("End", "end");
const chain = (...steps) => { const all = [start, ...steps, end]; return { id: "t", name: "Orders", kind: "starter", groups: [], activities: all, transitions: all.slice(1).map((item, index) => line(all[index].id, item.id)) }; };
const flow = (steps, transitions, extra = {}) => ({ id: "t", name: "Orders", kind: "starter", groups: [], activities: steps, transitions, ...extra });
const review = (tasks, extra = {}) => reviewProject({ id: "p", name: "Shop", active_environment: "local", tasks: [tasks].flat(), resources: [], schemas: [], properties: { local: [] }, ...extra }, rules).findings;
const titled = (title, tasks, extra) => review(tasks, extra).filter(item => item.title === title);
const connection = (id, config, extra = {}) => ({ id, name: id, type: "http", config, ...extra });

/* ------------------------------------------------------------------ SQL */

const EVERY_ROW = "SQL that changes every row", STAR = "Queries that read every column", BUILT = "SQL built from message values";
const sql = (title, text, type = "jdbc") => titled(title, chain(step("Sql", type, { sql: text }))).length;
for (const [text, found] of [
  ["DELETE FROM orders", 1], ["update orders set a=1", 1], ["DELETE FROM orders WHERE id=1", 0], ["DELETE FROM orders -- WHERE id=1", 1], ["DELETE FROM orders /* where */", 1],
  ["UPDATE t SET note='where'", 1], ["UPDATE t SET note='it''s' WHERE id=1", 0], ["DELETE FROM orders\nWHERE id=1", 0], ["INSERT INTO a SELECT 1", 0], ["DELETE FROM t ${properties.filter}", 0], ["", 0],
]) test(`every row: ${JSON.stringify(text)} is ${found ? "reported" : "fine"}`, () => assert.equal(sql(EVERY_ROW, text), found));
// BUG: projectReview.ts:72 removes comments before text values, so -- or /* inside a value hides the real WHERE.
for (const text of ["UPDATE t SET note='a -- b' WHERE id=1", "UPDATE t SET mime='*/*', b='/*' WHERE a='*/'"])
  test(`every row: a comment sign inside a value does not hide the WHERE: ${text}`, () => assert.equal(sql(EVERY_ROW, text), 0));
for (const [text, found] of [["SELECT * FROM a", 1], ["select o.* from o", 1], ["SELECT count(*) FROM a", 0], ["SELECT 'select *' FROM a", 0], ["SELECT a -- select *\nFROM b", 0]])
  test(`every column: ${JSON.stringify(text)}`, () => assert.equal(sql(STAR, text), found));
for (const [text, found] of [["SELECT a FROM b WHERE c='${last.id}'", 1], ["SELECT a FROM ${properties.table}", 0], ["SELECT a FROM ${ connections.db.schema }.b", 0], ["SELECT a WHERE b=:id", 0]])
  test(`built from values: ${JSON.stringify(text)}`, () => assert.equal(sql(BUILT, text), found));
test("SELECT * is also found for Snowflake, but a log text is no SQL", () => assert.deepEqual([sql(STAR, "SELECT * FROM a", "snowflake"), sql(STAR, "SELECT * FROM a", "log")], [1, 0]));

/* ------------------------------------------------------------------ production names */

const IDENTITY = "Servers whose identity is not checked";
for (const [environment, level] of [["prod", "check"], ["Production", "check"], ["test", "tip"], ["pre-prod", "tip"]]) test(`an unchecked certificate in ${environment} is a ${level}`, () => {
  assert.equal(titled(IDENTITY, chain(), { resources: [connection("c", { url: "x", verifyTls: "false" })], properties: { [environment]: [] }, active_environment: environment })[0].level, level);
});
// BUG: projectReview.ts:51 only knows prod and production, unlike studioObjectName.ts:78 and backend main.py:627.
for (const environment of ["PRD", "prod-eu"]) test(`an unchecked certificate in ${environment} is a check, as it is a production environment`, () => {
  assert.equal(studioEnvironmentEnabled(environment), false);
  assert.equal(titled(IDENTITY, chain(), { resources: [connection("c", { url: "x", verifyTls: "false" })], properties: { [environment]: [] }, active_environment: environment })[0].level, "check");
});

/* ------------------------------------------------------------------ flow */

test("conditions need an Otherwise, which any unconditional path is", () => {
  const TITLE = "Conditions without an Otherwise path", steps = [start, step("A"), step("B"), end];
  const count = extra => titled(TITLE, flow(steps, [line("Start", "A", "success_condition"), ...extra])).length;
  assert.deepEqual([count([]), count([line("Start", "B", "error")]), count([line("Start", "B", "success_no_match")]), count([line("Start", "B")])], [1, 1, 0, 0]);
});
const SKIPPED = "Mappings that read an activity which may not have run";
const decision = (reader, extra = []) => flow([start, step("Check"), step("Load"), step("Send", "log", { inputMappings: { m: reader } }), end],
  [line("Start", "Check"), line("Check", "Load", "success_condition"), line("Check", "Send", "success_no_match"), line("Load", "Send"), line("Send", "End"), ...extra]);
for (const [reader, found] of [["${Load.id}", 1], ["${activities.Load.output.id}", 1], ["${Check.id}", 0], ["${last.id}", 0], ["coalesce(${Load.id}, '')", 0], ['__mina_constant__:"${Load.id}"', 0], ["${Loading.id}", 0]])
  test(`after a decision, ${reader} is ${found ? "reported" : "fine"}`, () => assert.equal(titled(SKIPPED, decision(reader)).length, found));
test("a source that another route always runs is not reported", () => assert.equal(titled(SKIPPED, decision("${Load.id}", [line("Check", "Load")])).length, 0));
test("a decision inside a circle ends, and is not reported because a later round can have run the source", () => assert.equal(titled(SKIPPED, decision("${Load.id}", [line("Send", "Check")])).length, 0));
test("activities named constructor do not disturb the search for skipped steps", () => {
  const task = decision("${constructor.id}");
  assert.equal(titled(SKIPPED, task).length, 0);
});
const LOST = "Errors that disappear";
test("a Catch is only fine when something is done with the error", () => {
  const caught = (...steps) => titled(LOST, flow([start, end, step("Catch", "catch"), ...steps], [line("Start", "End"), ...(steps.length ? [line("Catch", steps[0].id), line(steps[0].id, "End")] : [line("Catch", "End")])])).length;
  assert.deepEqual([caught(), caught(step("Log"))], [1, 0]);
  const returned = step("End2", "end", { inputMappings: { error: "${Catch.message}" } });
  assert.equal(titled(LOST, flow([start, end, step("Catch", "catch"), returned], [line("Start", "End"), line("Catch", "End2")])).length, 0);
});
test("an Error path straight to End is reported at the transition", () => {
  const [found] = titled(LOST, flow([start, step("A"), end], [line("Start", "A"), line("A", "End"), line("A", "End", "error")]));
  assert.deepEqual(found.location, { kind: "transition", taskId: "t", id: "A-End-error" });
});

/* ------------------------------------------------------------------ activities */

const PER_ITEM = "Calls made once per loop item";
const group = (id, type, members, extra = {}) => ({ id, name: id, type, member_activity_ids: members, config: {}, ...extra });
test("a call in a loop is found through a nested group, but not in a parallel one", () => {
  const count = groups => titled(PER_ITEM, { ...chain(step("Call", "http", { method: "GET" })), groups }).map(item => item.message);
  assert.match(count([group("Each", "for_each", []), group("Try", "scope", ["Call"], { parent_group_id: "Each" })])[0], /every item of Each/);
  assert.deepEqual(count([group("Par", "parallel_for_each", ["Call"])]), []);
  assert.deepEqual(count([group("A", "scope", ["Call"], { parent_group_id: "B" }), group("B", "scope", [], { parent_group_id: "A" })]), [], "a parent circle ends");
});
test("a POST that is repeated needs an Idempotency-Key", () => {
  const TITLE = "Requests that can arrive twice", count = config => titled(TITLE, chain(step("Post", "http", { method: "post", ...config }))).length;
  assert.deepEqual([count({ retryNonIdempotent: "true" }), count({ retryNonIdempotent: true, headers: { "Idempotency-Key": "${last.id}" } }), count({ retryNonIdempotent: "false" }), count({ method: "PUT", retryNonIdempotent: true })], [1, 0, 0, 0]);
});
test("a password in a log is found under every environment's type, once per name", () => {
  const TITLE = "Passwords written to the log", properties = { local: [property("db.pass", "", "string")], test: [property("db.pass", "hunter2", "password")] };
  const found = titled(TITLE, chain(step("Log", "log", { message: "${properties.db.pass} ${properties.db.pass}" })), { properties });
  assert.equal(found.length, 1);
  assert.equal(found[0].message, "Log logs db.pass.");
});
for (const [count, found] of [[38, 0], [39, 1]]) test(`a task of ${count + 2} activities is ${found ? "large" : "not large"}`, () => assert.equal(titled("Large tasks", chain(...Array.from({ length: count }, (_, index) => step(`L${index}`)))).length, found));

/* ------------------------------------------------------------------ connections and secrets */

test("no finding repeats a secret or the value of a property", () => {
  const findings = review(chain(step("Log", "log", { message: "${properties.api.token}", inputMappings: { x: "hunter2.example" } })), { resources: [connection("c", { url: "http://x", password: "hunter2" })],
    properties: { local: [property("api.token", "hunter2"), property("idle", "hunter2.example"), property("db", "hunter2", "password")], prod: [] } });
  assert.ok(findings.some(item => item.title === "Passwords stored in the project"));
  assert.doesNotMatch(JSON.stringify(findings), /hunter2/);
});
test("equal connections are reported once, whatever the order of their settings", () => {
  const TITLE = "Connections with the same settings";
  const found = titled(TITLE, chain(), { resources: [connection("a", { url: "x", proxy: "p" }), connection("b", { proxy: "p", url: "x", keyFile: "" }), connection("c", { url: "x" }), connection("d", {}), connection("e", {})] });
  assert.deepEqual(found.map(item => item.message), ["a and b have the same settings."]);
});
test("a connection that is empty elsewhere is reported once with all environments", () => {
  const found = titled("Connections not ready in other environments", chain(step("Call", "http", { resourceId: "c" })), { resources: [connection("c", { url: "${properties.url}" })],
    properties: { local: [property("url")], test: [property("url", "")], acc: [property("url", " ")], prod: [property("url", "x")] } });
  assert.deepEqual(found.map(item => item.message), ["c has no URL in test, acc."]);
});

/* ------------------------------------------------------------------ properties */

const UNREADABLE = "Properties the application cannot read", MISSING = "Mapped properties an environment does not have", EMPTY = "Mapped properties without a value", CIRCLE = "Properties that refer to each other in a circle", UNREAD = "Properties nothing reads", TYPED = "Values typed in instead of the property";
const log = message => chain(step("Log", "log", { message }));
test("a property read through another property is used, and missing where only the other one exists", () => {
  const properties = { local: [property("url", "http://${properties.host}"), property("host")], prod: [property("url", "http://${properties.host}")] };
  assert.equal(titled(UNREAD, log("${properties.url}"), { properties }).length, 0);
  assert.match(titled(MISSING, log("${properties.url}"), { properties })[0].message, /1 property missing from prod: host/);
});
test("a circle of properties is reported once for its environment, also when two activities use it", () => {
  const properties = { local: [property("a", "${properties.b}"), property("b", "${properties.a}")], prod: [property("a"), property("b")] };
  const found = titled(CIRCLE, chain(step("L1", "log", { m: "${properties.a}" }), step("L2", "log", { m: "${properties.b}" })), { properties });
  assert.deepEqual(found.map(item => item.where), ["local.properties"]);
  assert.equal(titled(CIRCLE, log("${properties.a}"), { properties: { local: [property("a", "${properties.a}")] } }).length, 1);
});
test("a value that names a property which does not exist is reported once", () => {
  const found = titled(UNREADABLE, chain(step("L1", "log", { m: "${properties.a}" }), step("L2", "log", { m: "${properties.a}" })), { properties: { local: [property("a", "${properties.gone}")] } });
  assert.deepEqual(found.map(item => item.message), ["a takes its value from gone, which does not exist."]);
});
test("a property named constructor is read and reported like any other", () => {
  assert.equal(titled(UNREADABLE, log("${properties.constructor}")).length, 1);
  assert.equal(titled(UNREADABLE, log("${properties.constructor}"), { properties: { local: [property("constructor")] } }).length, 0);
});
test("0 and false are values, blanks are not; an empty local value is only a tip", () => {
  const level = (local, prod = local) => titled(EMPTY, log("${properties.a}"), { properties: { local: [property("a", local)], prod: [property("a", prod)] } })[0]?.level;
  assert.deepEqual([level(0), level(false), level("  "), level("", "x"), level(null)], [undefined, undefined, "check", "tip", "check"]);
});
test("an activity whose name equals a property is a read of the activity", () => {
  const properties = { local: [property("Load.id")] };
  assert.equal(titled(UNREADABLE, chain(step("Load"), step("Log", "log", { m: "${Load.id}" })), { properties }).length, 0);
  assert.equal(titled(UNREADABLE, log("${Load.id}"), { properties }).length, 1);
});
test("program text and notes with a name in braces are not properties", () => {
  assert.equal(titled(UNREADABLE, chain(step("Py", "python", { code: "f'${connections.x}'", description: "${properties.gone}" }))).length, 0);
});
test("a typed-in address is reported at its place and the property not as unread too", () => {
  const properties = { local: [property("shop.url", "https://shop.example")] };
  const [found] = titled(TYPED, log(" https://shop.example "), { properties });
  assert.equal(found.where, "Default/Orders / Log");
  assert.equal(titled(UNREAD, log("https://shop.example"), { properties }).length, 0);
  assert.equal(titled(TYPED, log("short"), { properties: { local: [property("a", "short")] } }).length, 0);
});
test("a library task uses properties but gets no findings of its own", () => {
  const library = { ...log("${properties.a} ${properties.gone}"), id: "l", library_origin: { alias: "x" } };
  assert.equal(titled(UNREAD, [chain(), library], { properties: { local: [property("a")] } }).length, 0);
  assert.equal(titled(UNREADABLE, [chain(), library]).length, 0);
});

/* ------------------------------------------------------------------ tests, calls and the report */

test("a test case of a removed activity or task is reported, one that fits is not", () => {
  const suites = cases => ({ test_suites: { Nightly: { cases } } });
  const count = item => titled("Tests that no longer match the application", chain(step("Log")), suites([item])).length;
  assert.deepEqual([count({ task: "t", mocks: [{ task: "t", activity: "Log" }] }), count({ task: "t", mocks: [{ task: "t", activity: "constructor" }] }), count({ task: "gone" }), count({ task: "t", assertions: [{ on: "result" }] })], [0, 1, 1, 0]);
});
test("a damaged suite does not stop the review", () => {
  for (const suite of [null, {}, { cases: null }, { cases: "x" }, { cases: [null] }]) assert.ok(Array.isArray(review(chain(), { test_suites: { S: suite } })));
});
test("Subtasks in a circle are reported once per call", () => {
  const sub = (id, other) => ({ ...chain(step("Call", "call_task", { taskId: other })), id, name: id, kind: "subtask" });
  assert.equal(titled("Subtasks that call themselves again", [sub("a", "b"), sub("b", "a")]).length, 1);
});
test("an empty project is reviewed", () => {
  const result = reviewProject({ id: "p", name: "", active_environment: "local", tasks: [], resources: [], schemas: [], properties: {} }, rules);
  assert.deepEqual([result.findings, reviewSize(result), reviewVerdict([])], [[], "0 tasks · 0 activities · 0 connections", "No problems found."]);
});
test("findings are ordered by level, have unique ids and group by cause", () => {
  const findings = review([log("${properties.a} ${properties.b}")], { resources: [connection("c", { password: "x", verifyTls: "false" })], properties: { local: [], prod: [] } });
  const order = findings.map(item => ["fix", "check", "tip"].indexOf(item.level));
  assert.deepEqual(order, [...order].sort());
  assert.equal(new Set(findings.map(item => item.id)).size, findings.length);
  const groups = reviewGroups(findings);
  assert.equal(groups.reduce((total, item) => total + item.findings.length, 0), findings.length);
  assert.equal(groups.find(item => item.title === UNREADABLE).findings.length, 2);
});
for (const [levels, text] of [[["fix", "tip"], "Not ready: 1 problem must be fixed first."], [["check", "check"], "Nothing blocks this application, but 2 points need a check before go-live."], [["tip"], "No problems found, only suggestions."]])
  test(`the verdict on ${levels}`, () => assert.equal(reviewVerdict(levels.map(level => ({ level }))), text));
