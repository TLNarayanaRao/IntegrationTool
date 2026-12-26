// Test All Connections and Call Map.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { entrySource } from "./starter-source.mjs";
import ts from "typescript";
import { linkPropertyNames, propertyNamesUrl } from "./property-names-source.mjs";

const read = name => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");
const encode = code => `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`;
const { fillProperties, propertyDisplay, propertyReferences } = await import(propertyNamesUrl);
const compile = name => ts.transpileModule(linkPropertyNames(read(name)), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { callMap } = await import(encode(compile("callMap.ts").replace('"./taskEntry"', JSON.stringify(encode(ts.transpileModule(entrySource, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText))).replace('"./debugTaskTree"', JSON.stringify(encode(compile("debugTaskTree.ts"))))));
const { checkConnections, connectionTimeout, resolveConnection } = await import(encode(compile("connectionChecks.ts")));

const call = (id, config) => ({ id, name: `Call-${id}`, type: "call_task", config });
const task = (id, kind = "subtask", ...activities) => ({ id, name: id, kind, activities });
const shape = map => map.rows.map(row => [row.depth, row.task?.id || row.detail, row.note || ""]);

test("the call map follows calls and explains repeats, recursion and missing Subtasks", () => {
  const map = callMap([
    task("main", "starter", call("1", { taskId: "a" }), call("2", { taskId: "b" }), call("3", { taskId: "gone" }), call("4", { dynamicTaskId: "${input.name}" })),
    task("a", "subtask", call("5", { taskId: "b" })), task("b", "subtask", call("6", { dynamicTaskId: "a" })), task("alone"),
    task("x", "subtask", call("7", { taskId: "y" })), task("y", "subtask", call("8", { taskId: "x" }))]);
  assert.deepEqual(shape(map), [[0, "main", ""], [1, "a", ""], [2, "b", ""], [3, "a", "recursion"], [1, "b", "repeated"], [1, "gone", "missing"], [1, "${input.name}", "dynamic"],
    [0, "alone", ""], [0, "x", ""], [1, "y", ""], [2, "x", "recursion"]]);
  assert.deepEqual([map.firstUnreached, map.unreached, map.recursion, map.missing, map.dynamic], [7, 3, 2, 1, 1]);
  assert.equal(new Set(map.rows.map(row => row.key)).size, map.rows.length);
});

test("a very long chain and a wide fan-out stay fast and complete", () => {
  const chain = Array.from({ length: 5000 }, (_, index) => task(`t${index}`, index ? "subtask" : "starter", ...(index < 4999 ? [call(`c${index}`, { taskId: `t${index + 1}` })] : [])));
  assert.equal(callMap(chain).rows.length, 5000);
  const diamond = Array.from({ length: 40 }, (_, index) => task(`d${index}`, index ? "subtask" : "starter", ...(index < 39 ? [call("l", { taskId: `d${index + 1}` }), call("r", { taskId: `d${index + 1}` })] : [])));
  assert.equal(callMap(diamond).rows.length, 79);
});

test("properties are filled in and undefined ones are named", () => {
  const { resource, missing } = resolveConnection({ id: "1", name: "Db", type: "jdbc", config: { host: "${properties.db.host}", port: 5, user: "${properties.db.user}" } }, [{ key: "db.host", value: "h" }]);
  assert.deepEqual([resource.config, missing], [{ host: "h", port: 5, user: undefined }, ["db.user"]]);
  assert.deepEqual(resolveConnection({ id: "1", name: "P", type: "pubsub", config: { mode: "memory" } }, []).resource.config, { authenticationType: "Service Account JSON" });
  assert.deepEqual([connectionTimeout({}), connectionTimeout({ connectionTimeoutSeconds: 1 }), connectionTimeout({ connectionTimeoutSeconds: "x" }), connectionTimeout({ connectionTimeoutSeconds: 900 })], [33000, 5000, 33000, 65000]);
});

test("a connection reads its properties in every form the runtime accepts", () => {
  const properties = [{ key: "connections.db.host", value: "h" }, { key: "db.name", value: "${connections.db.host}-orders" }, { key: "db.pool", value: { size: 7, hosts: ["a", "b"] } }];
  const { resource, missing } = resolveConnection({ id: "1", name: "Db", type: "jdbc", config: { host: "${connections.db.host}", name: "${properties.db.name}", size: "${properties.db.pool.size}",
    second: "${properties.db.pool.hosts[2]}", url: "jdbc:postgresql://${connections.db.host}/${properties.db.name}", gone: "${connections.db.gone}", part: "x-${properties.db.none}" } }, properties);
  assert.deepEqual(resource.config, { host: "h", name: "h-orders", size: 7, second: "b", url: "jdbc:postgresql://h/h-orders", gone: undefined, part: "x-" });
  assert.deepEqual(missing, ["connections.db.gone", "db.none"]);
  assert.deepEqual(propertyReferences(["${connections.db.host}", "${connections.db.gone}", "${Step.x}"], new Set(["connections.db.host"])), ["connections.db.host", "connections.db.gone"]);
  // A property that refers to itself ends instead of hanging Studio.
  assert.equal(typeof fillProperties("${properties.a}", new Map([["a", "${properties.a}"]])), "string");
  assert.equal(fillProperties("${input.id}", new Map()), "${input.id}");
});

test("property lists hide passwords and show JSON as JSON", () => {
  assert.deepEqual([{ value: "s3", data_type: "password" }, { value: "", data_type: "password" }, { value: { a: 1 }, data_type: "json" }, { value: false, data_type: "boolean" }, undefined].map(item => propertyDisplay(item)),
    ["••••••", "empty", '{"a":1}', "false", "empty"]);
  assert.equal(propertyDisplay({ value: "x", data_type: "string" }, true), "••••••");
  assert.equal(fillProperties("a=${properties.a}", new Map([["a", { b: 1 }]])), 'a={"b":1}');
  // No list in Studio prints a property's value itself.
  for (const name of ["ActivityEditor.tsx", "SharedConnectionDialog.tsx"]) assert.doesNotMatch(read(name), /String\((?:item|property)\.value/, name);
});

test("every connection gets one final result, four at a time, and Stop ends the rest", async t => {
  const original = globalThis.fetch;
  t.after(() => { globalThis.fetch = original; });
  let active = 0, most = 0;
  globalThis.fetch = async (_url, options) => {
    most = Math.max(most, ++active);
    await new Promise(resolve => setTimeout(resolve, 5));
    active -= 1;
    const { config } = JSON.parse(options.body);
    if (config.host === "down") throw new TypeError("Failed to fetch");
    return { ok: config.host !== "invalid", status: 422, json: async () => config.host === "invalid" ? { detail: [{}] } : config.host === "refused" ? { ok: false, message: "Refused" } : { ok: true, message: "Ready" } };
  };
  const item = (id, host) => ({ id, name: id, type: "http", config: { host } });
  const list = [...Array.from({ length: 9 }, (_, index) => item(`n${index}`, "up")), item("down", "down"), item("invalid", "invalid"), item("refused", "refused"), item("unset", "${properties.none}"), item("blank", "")];
  const run = async signal => { const final = {}; await checkConnections(list, [], resource => resource.config.host ? [] : ["Host"], (id, check) => { final[id] = check; }, signal); return final; };
  const final = await run(new AbortController().signal);
  assert.equal(most, 4);
  assert.deepEqual(["n0", "down", "invalid", "refused", "unset", "blank"].map(id => final[id].state), ["ok", "failed", "failed", "failed", "incomplete", "incomplete"]);
  assert.match(final.unset.message, /none/);
  assert.equal(final.invalid.message, "Studio returned 422");
  assert.equal(Object.keys(final).length, list.length);
  const stopped = new AbortController();
  stopped.abort();
  assert.ok(Object.values(await run(stopped.signal)).every(check => check.state === "stopped"));
});

test("both dialogs use the modal layer, stay in the viewport and are in the menus", () => {
  const main = read("main.tsx");
  for (const label of ["Call Map", "Test All Connections"]) assert.match(main, new RegExp(`label: "${label}"`));
  for (const name of ["CallMapDialog.tsx", "ConnectionTestDialog.tsx"]) assert.match(read(name), /<ModalLayer onEscape=\{onClose\}>/);
  assert.match(read("environment-compare.css"), /max-height: calc\(100dvh - 24px\)/);
});
