import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true }, appType: "custom", logLevel: "silent" });
const { reviewProject, reviewGroups, reviewVerdict } = await vite.ssrLoadModule("/src/projectReview.ts");
const { reviewHtml, reviewCsv } = await vite.ssrLoadModule("/src/projectReviewReport.ts");
const { propertyReferences, propertyCalls } = await vite.ssrLoadModule("/src/propertyNames.ts");
test.after(() => vite.close());

const fields = [{ key: "url", label: "URL" }, { key: "password", label: "Password", password: true }, { key: "proxy", label: "Proxy" },
  { key: "keyFile", label: "Key file", when: config => config.tls === "true" }, { key: "verifyTls", label: "Verify" }];
const rules = { validate: () => [], activityFields: () => [], missingFields: item => String(item.config.url ?? "").trim() ? [] : ["URL"], connectionFields: () => fields };
const property = (key, value = "", data_type = "string") => ({ key, value, data_type });
const step = (id, type = "log", config = {}) => ({ id, name: id, type, config });
const line = (source, target, type = "success", extra = {}) => ({ id: `${source}-${target}`, source, target, type, ...extra });
const start = step("Start", "start"), end = step("End", "end");
const chain = (...steps) => ({ id: "t", name: "Orders", kind: "starter", groups: [], activities: [start, ...steps, end],
  transitions: [start, ...steps, end].slice(1).map((item, index) => line([start, ...steps, end][index].id, item.id)) });
const project = (task, extra = {}) => ({ id: "p", name: "Shop", active_environment: "local", tasks: [task].flat(), resources: [], schemas: [], properties: { local: [], prod: [] }, ...extra });
const review = (task, extra) => reviewProject(project(task, extra), rules).findings;
const titled = (findings, title) => findings.filter(item => item.title === title);
const flagged = (title, task, extra) => titled(review(task, extra), title).length;

const UNREADABLE = "Properties the application cannot read", MISSING = "Mapped properties an environment does not have", EMPTY = "Mapped properties without a value";

test("every form the runtime accepts counts as a use of the property", () => {
  const keys = new Set(["a.b", "connections.x.host", "limits"]);
  assert.deepEqual(propertyReferences({ m: "${properties.a.b}", n: ["${connections.x.host}", "${properties.limits.max[0].id}"], o: "${Start.a}" }, keys), ["a.b", "connections.x.host", "limits"]);
  assert.deepEqual(propertyCalls(String.raw`xpath1("project:getMinaProperty(\"a.b\")") getMinaProperty('c')`), ["a.b", "c"]);
  const reads = ["${properties.key}", "x-${properties.key}", "project:getMinaProperty('key')"];
  for (const message of reads) assert.equal(flagged("Properties nothing reads", chain(step("Log", "log", { message })), { properties: { local: [property("key", "v")] } }), 0, message);
  assert.equal(flagged("Properties nothing reads", chain(step("Log", "log", { message: "x" })), { properties: { local: [property("key", "v")] } }), 1);
});

test("a mapped property missing from an environment is reported wherever it is mapped", () => {
  const properties = { local: [property("key", "v")], prod: [] }, plain = chain(step("Log"));
  const condition = { ...plain, transitions: [line("Start", "Log", "success_condition", { condition: "${properties.key} = 'v'" }), line("Start", "End", "success_no_match"), line("Log", "End")] };
  const loop = { ...plain, groups: [{ id: "g", name: "Each", type: "for_each", member_activity_ids: ["Log"], config: { end: "${properties.key}" } }] };
  for (const task of [chain(step("Log", "log", { inputMappings: { a: "${properties.key}" } })), condition, loop]) {
    const [found] = titled(review(task, { properties }), MISSING);
    assert.match(found?.message || "", /1 property missing from prod: key/);
    assert.equal(found.level, "fix");
    assert.equal(titled(review(task, { properties: { local: properties.local, prod: properties.local } }), MISSING).length, 0);
  }
  assert.equal(flagged(MISSING, plain, { properties }), 0);
});

test("names the runtime cannot find are explained", () => {
  const properties = { local: [property("Order.Topic", "v"), property("limits", { max: 1 }, "json")] };
  const message = text => titled(review(chain(step("Log", "log", { message: text })), { properties }), UNREADABLE)[0];
  assert.match(message("${properties.order.topic}").remedy, /Did you mean Order\.Topic/);
  assert.match(message("${properties.other}").message, /The value is empty/);
  assert.match(message("${connections.other.host}").message, /The text itself is sent/);
  assert.match(message("${Order.Topic}").remedy, /\$\{properties\.Order\.Topic\}/);
  assert.match(message("bw:getModuleProperty('Order.Topic')").remedy, /getMinaProperty/);
  for (const fine of ["${properties.Order.Topic}", "${properties.limits.max}", "${Start.Order.Topic}", "text"]) assert.equal(message(fine), undefined, fine);
  const constant = mapping => flagged("Properties sent as plain text", chain(step("Log", "log", { inputMappings: { a: mapping } })), { properties });
  assert.equal(constant('__mina_constant__:"${properties.Order.Topic}"'), 1);
  assert.equal(constant({ $rule: "value-of", constant: "${properties.Order.Topic}" }), 1);
  assert.equal(constant("${properties.Order.Topic}"), 0);
});

test("a mapped property without a value is reported per environment, a password too", () => {
  const task = chain(step("Log", "http", { header: "${properties.key}" }));
  const found = (local, prod, type) => titled(review(task, { properties: { local: [property("key", local, type)], prod: [property("key", prod, type)] } }), EMPTY);
  assert.deepEqual(found("v", "v"), []);
  assert.deepEqual(found(0, false), []);
  assert.equal(found("v", "")[0].level, "check");
  assert.equal(found("v", "")[0].where, "prod.properties");
  assert.equal(found("", "v")[0].level, "tip");
  assert.match(found("v", " ", "password")[0].remedy, /Control Plane/);
});

test("an optional connection field is only reported when another environment has it", () => {
  const connection = config => ({ id: "c", name: "Api", type: "http", config: { url: "https://shop.example", ...config } });
  const task = chain(step("Send", "http", { resourceId: "c" }));
  const found = (config, local, prod) => flagged(EMPTY, task, { resources: [connection(config)], properties: { local: [property("x", local)], prod: [property("x", prod)] } });
  assert.equal(found({ proxy: "${properties.x}" }, "", ""), 0);
  assert.equal(found({ proxy: "${properties.x}" }, "v", ""), 1);
  assert.equal(found({ keyFile: "${properties.x}" }, "v", ""), 0); // the form hides it
  assert.equal(found({ keyFile: "${properties.x}", tls: "true" }, "v", ""), 1);
  assert.equal(found({ url: "${properties.x}" }, "v", ""), 0); // listed with the connection
});

test("a property that takes its value from another one is followed", () => {
  const task = chain(step("Log", "log", { message: "${properties.a}" }));
  const local = (...items) => review(task, { properties: { local: items } });
  assert.equal(titled(local(property("a", "${properties.b}"), property("b", "v")), "Properties nothing reads").length, 0);
  assert.match(titled(local(property("a", "${properties.gone}")), UNREADABLE)[0].message, /a takes its value from gone/);
  assert.equal(titled(local(property("a", "${properties.b}"), property("b", "${properties.a}")), "Properties that refer to each other in a circle").length, 1);
});

test("a value typed in instead of its property is found, but never shown", () => {
  const extra = { properties: { local: [property("shop.topicName", "orders.incoming"), property("secret.password", "hunter2-long", "password")] } };
  const findings = review(chain(step("Send", "kafka", { topic: "orders.incoming", other: "hunter2-long" })), extra);
  const [found] = titled(findings, "Values typed in instead of the property");
  assert.match(found.message, /value of shop\.topicName \(local\)/);
  assert.match(titled(findings, "Properties nothing reads")[0].message, /secret\.password/);
  assert.doesNotMatch(JSON.stringify(findings), /orders\.incoming|hunter2/);
});

test("task flow and failure rules", () => {
  const branch = other => ({ ...chain(step("Log")), transitions: [line("Start", "Log", "success_condition", { condition: "true()" }), line("Log", "End"), ...other] });
  assert.equal(flagged("Conditions without an Otherwise path", branch([])), 1);
  assert.equal(flagged("Conditions without an Otherwise path", branch([line("Start", "End", "success_no_match")])), 0);
  const skipped = mapping => ({ id: "t", name: "T", kind: "starter", groups: [], activities: [start, step("Read"), step("Use", "log", { inputMappings: { a: mapping } }), end],
    transitions: [line("Start", "Read", "success_condition", { condition: "true()" }), line("Start", "Use", "success_no_match"), line("Read", "Use"), line("Use", "End")] });
  const title = "Mappings that read an activity which may not have run";
  assert.equal(flagged(title, skipped("${Read.id}")), 1);
  assert.equal(flagged(title, skipped("coalesce(${Read.id}, 'x')")), 0);
  assert.equal(flagged(title, skipped("${Start.id}")), 0);
  const failing = target => ({ ...chain(step("Send", "http"), step("Log")), transitions: [line("Start", "Send"), line("Send", "End"), line("Send", target, "error"), line("Log", "End")] });
  assert.equal(flagged("Errors that disappear", failing("End")), 1);
  assert.equal(flagged("Errors that disappear", failing("Log")), 0);
  const caught = mapping => ({ ...chain(step("Send", "http")), activities: [start, step("Send", "http"), step("Catch", "catch"), step("End", "end", { inputMappings: { reason: mapping } })],
    transitions: [line("Start", "Send"), line("Send", "End"), line("Catch", "End")] });
  assert.equal(flagged("Errors that disappear", caught("'failed'")), 1);
  assert.equal(flagged("Errors that disappear", caught("${Catch.message}")), 0);
});

test("SAP starters: one listener for each program ID", async () => {
  const { sapListenerConflicts } = await vite.ssrLoadModule("/src/httpRoutes.ts");
  const starter = (operation, config = {}) => step("Hear", "sap", { operation, resourceId: "ecc", ...config });
  const resources = [{ id: "ecc", config: { programId: "MINA", gatewayHost: "gw", gatewayService: "sapgw00" } }, { id: "copy", config: { programId: "${properties.program}", gatewayHost: "GW", gatewayService: "sapgw00" } }];
  const conflicts = (...items) => sapListenerConflicts(items.map((item, index) => ({ id: `t${index}`, name: `T${index}`, activities: [item] })), resources, value => value === "${properties.program}" ? "mina" : value).length;
  const orders = starter("idoc_listener", { idocType: "ORDERS05" });
  assert.equal(conflicts(orders, starter("idoc_listener", { idocType: "MATMAS05" })), 1);
  assert.equal(conflicts(orders, starter("rfc_bapi_listener", { functionName: "Z_CALL" })), 1);
  assert.equal(conflicts(orders, starter("idoc_listener", { resourceId: "copy" })), 1);
  assert.equal(conflicts(orders, starter("rfc_bapi_listener", { programId: "OTHER" })), 0);
  assert.equal(conflicts(orders, starter("idoc_listener", { messagingSource: "EMS" })), 0);
  assert.equal(conflicts(orders, starter("invoke_rfc_bapi")), 0);
});

test("listeners: ports, answers and confirmations", async () => {
  const { listenerPortConflicts } = await vite.ssrLoadModule("/src/httpRoutes.ts");
  const mllp = (config = {}, id = "Hear") => step(id, "basic", { operation: "mllp_receive", port: 2575, allowedClients: "10.0.0.0/8", tls: true, ...config });
  const starts = (first, ...rest) => { const all = [first, ...rest, end]; return { ...chain(), activities: all, transitions: all.slice(1).map((item, index) => line(all[index].id, item.id)) }; };
  const conflicts = (...items) => listenerPortConflicts(items.map((item, index) => ({ id: `t${index}`, name: `T${index}`, activities: [item] })), [{ id: "c", config: { port: "2575" } }], value => value === "${properties.port}" ? 2575 : value).length;
  assert.equal(conflicts(mllp(), mllp()), 1);
  assert.equal(conflicts(mllp(), mllp({ port: "${properties.port}" })), 1);
  assert.equal(conflicts(mllp(), mllp({ port: 2576 })), 0);
  assert.equal(conflicts(mllp({ host: "10.1.1.1" }), mllp({ host: "10.1.1.2" })), 0);
  const http = step("Http", "http_listener", { resourceId: "c", path: "/a" });
  assert.equal(conflicts(http, mllp()), 1);
  assert.equal(conflicts(http, http), 0); // one HTTP server serves several paths
  const unanswered = "Messages that are never answered", unconfirmed = "Messages that are never confirmed";
  assert.equal(flagged(unanswered, starts(mllp({ acknowledgeMode: "By the flow" }))), 1);
  assert.equal(flagged(unanswered, starts(mllp({ acknowledgeMode: "By the flow" }), step("Reply", "basic", { operation: "mllp_reply" }))), 0);
  assert.equal(flagged(unanswered, starts(mllp())), 0);
  assert.equal(flagged("Messages a failed job loses", starts(mllp({ acknowledgeMode: "On receive" }))), 1);
  assert.equal(flagged("Services anyone can call", starts(mllp({ allowedClients: "" }))), 1);
  assert.equal(flagged("Services anyone can call", starts(mllp({ allowedClients: "", host: "127.0.0.1" }))), 0);
  const queue = acknowledgeMode => step("Read", "ems", { operation: "queue_receiver", acknowledgeMode });
  assert.equal(flagged(unconfirmed, starts(queue("Client"))), 1);
  assert.equal(flagged(unconfirmed, starts(queue("Client"), step("Done", "confirm"))), 0);
  assert.equal(flagged(unconfirmed, starts(queue("Auto"))), 0);
  const shared = { id: "s", name: "Finish", kind: "subtask", groups: [], activities: [start, step("Done", "confirm"), end], transitions: [line("Start", "Done"), line("Done", "End")] };
  assert.equal(flagged(unconfirmed, [starts(queue("Client"), step("Call", "call_task", { taskId: "s" })), shared]), 0);
});

test("a saved test of a removed activity is reported", () => {
  const title = "Tests that no longer match the application";
  const suites = item => ({ test_suites: { Orders: { cases: [{ task: "t", ...item }] } } });
  assert.equal(flagged(title, chain(step("Log")), suites({ mocks: [{ task: "t", activity: "Log", output: {} }], assertions: [{ on: "result", path: "" }] })), 0);
  assert.equal(flagged(title, chain(step("Log")), suites({ verify: [{ task: "t", activity: "Gone", times: 1 }] })), 1);
  assert.equal(flagged(title, chain(step("Log")), suites({ task: "removed" })), 1);
});

test("activity rules", () => {
  const sql = text => review(chain(step("Query", "jdbc", { sql: text }))).map(item => item.title);
  assert.ok(sql("select id from orders where id = ${Start.id}").includes("SQL built from message values"));
  assert.ok(!sql("select id from ${properties.table} where id = :id").includes("SQL built from message values"));
  assert.ok(sql("delete from orders -- where").includes("SQL that changes every row"));
  assert.ok(!sql("delete from orders where id = :id").includes("SQL that changes every row"));
  assert.ok(sql("select * from orders").includes("Queries that read every column"));
  assert.ok(!sql("select count(*) from orders").includes("Queries that read every column"));
  const logged = type => flagged("Passwords written to the log", chain(step("Log", "log", { message: "${properties.key}" })), { properties: { local: [property("key", "v", type)] } });
  assert.deepEqual([logged("password"), logged("string")], [1, 0]);
});

test("connection rules never show the secret", () => {
  const connection = (id, config) => ({ id, name: id, type: "http", config: { url: "https://shop.example", ...config } });
  const findings = review(chain(step("Send", "http", { resourceId: "a" })), { resources: [connection("a", { password: "hunter2" }), connection("b", { password: "${properties.p}", verifyTls: "false" })],
    properties: { local: [property("p", "encrypted", "password"), property("api.token", "abc-plain")] } });
  assert.deepEqual(titled(findings, "Passwords stored in the project").map(item => item.level), ["fix", "fix"]);
  assert.equal(titled(findings, "Servers whose identity is not checked").length, 1);
  assert.doesNotMatch(JSON.stringify(findings), /hunter2|abc-plain/);
});

test("the short form of a connection property works in the review of other environments", () => {
  const extra = value => ({ resources: [{ id: "c", name: "Api", type: "http", config: { url: "${connections.api.url}" } }],
    properties: { local: [property("connections.api.url", "https://a.example")], prod: [property("connections.api.url", value)] } });
  const task = chain(step("Send", "http", { resourceId: "c" }));
  assert.equal(flagged("Connections not ready in other environments", task, extra("")), 1);
  assert.equal(flagged("Connections not ready in other environments", task, extra("https://b.example")), 0);
});

test("the verdict, the groups and the downloads follow the findings", () => {
  assert.equal(reviewVerdict([]), "No problems found.");
  const name = "<img src=x onerror=alert(1)>", task = { ...chain(step("Log", "log", { message: "${properties.gone}" })), name };
  const result = reviewProject({ ...project(task), name }, rules);
  assert.match(reviewVerdict(result.findings), /^Not ready: 1 problem must be fixed first/);
  assert.equal(reviewGroups(result.findings).reduce((total, group) => total + group.findings.length, 0), result.findings.length);
  assert.equal(new Set(result.findings.map(item => item.id)).size, result.findings.length);
  const html = reviewHtml(name, result, result.findings, "today");
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /Must fix/);
  assert.equal(reviewCsv(result.findings).trim().split(/\r?\n/).length, result.findings.length + 1);
});

test("the shipped samples define every property they map", async () => {
  const folder = new URL("../public/samples/", import.meta.url), { readdir, readFile } = await import("node:fs/promises");
  for (const file of (await readdir(folder)).filter(name => name.endsWith(".json"))) {
    const sample = JSON.parse(await readFile(new URL(file, folder), "utf8"));
    if (!Array.isArray(sample.tasks)) continue;
    const keys = new Set(Object.values(sample.properties || {}).flat().map(item => item.key));
    assert.deepEqual([...new Set(propertyReferences([sample.tasks, sample.resources], keys))].filter(key => !keys.has(key)), [], file);
  }
});

test("a value inside text in a file or topic name is reported, because Configuration does not replace it", () => {
  const title = "Values inside text in Configuration", file = (path, more = {}) => chain(step("Write", "file", { operation: "write", path, ...more }));
  const [found] = titled(review(file("out/${vars.index}.txt")), title);
  assert.equal(found.message, "Write uses out/${vars.index}.txt as it stands: ${vars.index} is not replaced there.");
  assert.match(found.remedy, /Map path on the Input tab/);
  assert.equal(flagged(title, chain(step("Send", "kafka", { topic: "orders-${Start.region}" }))), 1);
  for (const path of ["out/a.txt", "${vars.path}", "${properties.folder}/a.txt", "concat('out/',${vars.index})"]) assert.equal(flagged(title, file(path)), 0, path);
  assert.equal(flagged(title, file("out/${vars.index}.txt", { inputMappings: { path: "out/${vars.index}.txt" } })), 0);
  assert.equal(flagged(title, chain(step("Log", "log", { message: "x ${vars.index}", path: "a ${vars.b}" }))), 0);
});
