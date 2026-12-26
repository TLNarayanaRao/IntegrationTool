import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";
import vm from "node:vm";
import { dataContractsCode } from "./data-contracts-source.mjs";

const context = vm.createContext({});
vm.runInContext(await dataContractsCode(), context);
const f = (key, label, type = "text", help = "") => ({ key, label, type, help });
const d = (key, label, type = "string", required = false, help = "") => ({ key, label, type, required, help });
const file = (operation, config = {}) => context.fileContract(f, d, operation, { operation, ...config });
const jdbc = (operation, config = {}) => context.jdbcContract(f, d, operation, { operation, ...config });
const keys = fields => [...fields].map(field => field.key);
const visible = (fields, config) => keys([...fields].filter(field => !field.when || field.when(config)));
const python = name => readFile(new URL(`../../backend/app/${name}.py`, import.meta.url), "utf8");

test("the File Poller shows what happens to files after the task", () => {
  const fields = file("poll").configuration;
  assert.ok(visible(fields, {}).includes("redeliverFailedFiles"));
  assert.ok(!visible(fields, { postAction: "Delete" }).includes("moveTo"));
  assert.ok(visible(fields, { postAction: "Move" }).includes("moveTo"));
  assert.ok(!visible(fields, { failedMoveTo: "D:/failed" }).includes("redeliverFailedFiles"));
  assert.ok(visible(fields, {}).includes("stableSeconds"));
  assert.equal([...fields].find(field => field.key === "moveTo").required, true); // the Attention window asks for it
});

test("Wait for File is offered, mapped and handled by the runtime", async () => {
  const contract = file("wait");
  assert.ok(!visible(contract.configuration, { waitFor: "Deleted" }).includes("stableSeconds"));
  assert.ok(["completed", "exists", "waitedSeconds", "fileInfo"].every(key => keys(contract.output).includes(key)));
  assert.match(await readFile(new URL("../src/main.tsx", import.meta.url), "utf8"), /\["wait", "Wait for File", "file-poller"\]/);
  const [operations, exporter] = await Promise.all([python("file_operations"), python("raw_python")]);
  assert.match(operations, /'compare_content','wait'\}/);
  assert.match(exporter, /'compare_content', 'wait'/);
});

test("every File and JDBC setting on screen is read by the runtime", async () => {
  const runtime = (await Promise.all(["file_operations", "file_batches", "jdbc", "runtime", "main"].map(python))).join("\n");
  const settings = new Set([
    ...["read", "write", "list", "delete", "rename", "copy", "compare_content", "checksum", "mkdir", "exists", "poll", "wait", "path_parts",
      "read_batch_delimited", "read_batch_text", "read_batch_xml", "read_batch_json"].flatMap(name => { const contract = file(name); return [...keys(contract.configuration), ...keys(contract.input)]; }),
    ...["query", "dynamic", "insert", "update", "delete", "call", "truncate", "metadata"].flatMap(name => { const contract = jdbc(name, { overrideJdbcConnection: true }); return [...keys(contract.configuration), ...keys(contract.input)]; }),
  ]);
  for (const key of settings) assert.ok(runtime.includes(`'${key}'`) || runtime.includes(`"${key}"`), key);
});

test("connection override values are inputs only when the override is on", () => {
  assert.ok(!keys(jdbc("query").input).some(key => key.startsWith("override")));
  for (const value of [true, "true", "Yes"]) assert.ok(keys(jdbc("insert", { overrideJdbcConnection: value }).input).includes("overridePassword"));
  assert.ok(keys(jdbc("insert").output).includes("rows"));
  assert.ok(!keys(jdbc("query").configuration).includes("useNil"));
  const sql = config => keys(jdbc("query", { sql: "SELECT 1", ...config }).input).includes("SqlStatement");
  assert.deepEqual([sql({}), sql({ overrideSqlStatement: true }), sql({ inputMappings: { SqlStatement: "x" } })], [false, true, true]);
});
