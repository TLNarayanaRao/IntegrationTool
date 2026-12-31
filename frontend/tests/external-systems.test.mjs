import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true }, appType: "custom", logLevel: "silent" });
const { externalSystems, parseAddresses, addressText, systemsCsv } = await vite.ssrLoadModule("/src/externalSystems.ts");
test.after(() => vite.close());
const show = (value, type) => parseAddresses(value, type).map(addressText);

test("addresses are read from URLs, broker lists and JDBC URLs, without credentials", () => {
  assert.deepEqual(show("https://user:p%40ss@api.example.com/v1?x=a,b"), ["api.example.com:443"]);
  assert.deepEqual(show("tcp://ems1:7222,tcp://ems2:7222"), ["ems1:7222", "ems2:7222"]);
  assert.deepEqual(show("failover:(tcp://mq1:61616,tcp://mq2:61616)?randomize=false"), ["mq1:61616", "mq2:61616"]);
  assert.deepEqual(show("k1:9092, k2:9093", "kafka"), ["k1:9092", "k2:9093"]);
  assert.deepEqual(show("jdbc:postgresql://a.example,b.example:5433/db"), ["a.example:5432", "b.example:5433"]);
  assert.deepEqual(show("jdbc:sqlserver://db.example:1444;databaseName=x"), ["db.example:1444"]);
  assert.deepEqual(show("jdbc:oracle:thin:@ora.example:1522:SID"), ["ora.example:1522"]);
  assert.deepEqual(show("jdbc:oracle:thin:@//ora.example/service"), ["ora.example:1521"]);
  assert.deepEqual(show("https://[2001:db8::1]:8443/x"), ["[2001:db8::1]:8443"]);
  for (const bad of ["", "not a host", "https://", "host:99999", "https://${x}/"]) assert.deepEqual(show(bad), [], bad);
});

const project = {
  name: "Orders", active_environment: "dev",
  tasks: [
    { id: "t", name: "Send", kind: "starter", activities: [
      { id: "in", name: "Listen", type: "http_listener", config: { resourceId: "web", url: "http://0.0.0.0:8080" } },
      { id: "hl7", name: "Hear HL7", type: "basic", config: { operation: "mllp_receive", host: "127.0.0.1", port: 2575 } },
      { id: "db", name: "Read", type: "jdbc", config: { resourceId: "db" } },
      { id: "call", name: "Call", type: "http", config: { url: "/orders", inputMappings: { url: '__mina_constant__:"https://partner.example/orders"' } } },
      { id: "dynamic", name: "Dynamic", type: "http", config: { inputMappings: { url: "${input.link}" } } }] },
    { id: "lib", name: "Library", kind: "subtask", library_origin: { alias: "x", public: true }, activities: [{ id: "a", name: "A", type: "http", config: { url: "https://library.example" } }] },
  ],
  resources: [
    { id: "db", name: "Orders DB", type: "jdbc", config: { host: "${properties.db.host}", port: "${properties.db.port}", password: "x" } },
    { id: "web", name: "Web", type: "http", config: { host: "0.0.0.0", port: 8080 } },
    { id: "mq", name: "Queue", type: "amqp", config: { hostPort: "${properties.mq}" } },
    { id: "key", name: "Secret", type: "http", config: { baseUrl: "${properties.secretUrl}" } },
  ],
  schemas: [],
  properties: {
    dev: [{ key: "db.host", value: "db.dev" }, { key: "db.port", value: 5432 }, { key: "mq", value: "mq.shared:5671" }, { key: "secretUrl", value: "https://hidden", data_type: "password" }],
    prod: [{ key: "db.host", value: "" }, { key: "db.port", value: 5432 }, { key: "mq", value: "mq.shared:5671" }, { key: "secretUrl", value: "https://hidden", data_type: "password" }],
  },
};

test("each environment shows its own addresses, gaps and secrets", () => {
  const rows = externalSystems(project, ["dev", "prod"]);
  const by = Object.fromEntries(rows.map(row => [row.name, row]));
  assert.deepEqual(Object.keys(by).sort(), ["Call", "Dynamic", "Orders DB", "Queue", "Secret"], "listeners, paths and libraries are left out");
  assert.deepEqual(by["Orders DB"].cells.dev.addresses.map(addressText), ["db.dev:5432"]);
  assert.deepEqual([by["Orders DB"].cells.prod.state, by["Orders DB"].cells.prod.detail], ["missing", "db.host"]);
  assert.deepEqual(by["Orders DB"].usedBy.map(use => use.name), ["Read"]);
  assert.deepEqual(by.Call.cells.dev.addresses.map(addressText), ["partner.example:443"]);
  assert.equal(by.Dynamic.cells.dev.state, "runtime");
  assert.equal(by.Secret.cells.dev.state, "secret");
  assert.equal(by.Queue.warning, "prod uses the same address as dev");
  assert.deepEqual(by.Queue.usedBy, []);
  assert.ok(!JSON.stringify(rows).includes("hidden"));
});

test("a property that refers to itself ends, and production on this computer is reported", () => {
  const properties = { prod: [{ key: "a", value: "${properties.a}" }, { key: "b", value: "localhost" }] };
  const resources = [{ id: "1", name: "Loop", type: "sftp", config: { host: "${properties.a}" } }, { id: "2", name: "Local", type: "sftp", config: { host: "${properties.b}" } }];
  const rows = externalSystems({ ...project, tasks: [], resources, properties }, ["prod"]);
  assert.equal(rows[0].cells.prod.state, "missing");
  assert.equal(rows[1].warning, "prod points to this computer");
  assert.deepEqual(rows[1].cells.prod.addresses.map(addressText), ["localhost:22"]);
});

test("the CSV has one line per address and cannot start a formula", () => {
  const rows = externalSystems({ ...project, resources: [{ ...project.resources[2], name: '=HYPERLINK("x")' }], tasks: [] }, ["dev", "prod"]);
  const lines = systemsCsv(rows, ["dev", "prod"]).trimEnd().split("\r\n");
  assert.equal(lines.length, 3);
  assert.equal(lines[1], `"dev","amqp","mq.shared","5671","'=HYPERLINK(""x"")","amqp","Host Port","","prod uses the same address as dev"`);
});

test("addresses inside a JSON property and in the short form are found", () => {
  const entries = [{ key: "api", value: { hosts: ["a.example", "b.example"], port: 8443 }, data_type: "json" }, { key: "connections.api.host", value: "c.example" }];
  const resource = (id, config) => ({ id, name: id, type: "http", config: { connectorMode: "client", ...config } });
  const rows = externalSystems({ ...project, tasks: [], properties: { prod: entries }, resources: [
    resource("json", { baseUrl: "https://${properties.api.hosts[2]}:${properties.api.port}/x" }), resource("short", { baseUrl: "https://${connections.api.host}/x" }),
    resource("gone", { baseUrl: "https://${properties.api.none}/x" })] }, ["prod"]);
  assert.deepEqual(rows.map(row => [row.name, row.cells.prod.state, row.cells.prod.addresses.map(addressText).join()]),
    [["json", "ok", "b.example:8443"], ["short", "ok", "c.example:443"], ["gone", "missing", ""]]);
});
