import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFileSync } from "node:fs";
import { createServer } from "vite";

let server;
before(async () => { server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "error" }); });
after(() => server.close());
const f = (key, label, type = "text", help = "") => ({ key, label, type, help });
const d = (key, label, type = "string", required = false, help = "") => ({ key, label, type, required, help });
const visible = (fields, config) => fields.filter(field => !field.when || field.when(config)).map(field => field.key);

test("pagination settings appear only for the selected mode", async () => {
  const { httpPagingFields } = await server.ssrLoadModule("/src/activities/httpContracts.ts");
  const fields = httpPagingFields(f);
  assert.deepEqual(visible(fields, {}), ["pagination"]);
  assert.deepEqual(visible(fields, { pagination: "none" }), ["pagination"]);
  assert.deepEqual(visible(fields, { pagination: "next_url" }), ["pagination", "pageItemsPath", "pageNextPath", "pageSizeParameter", "pageSize", "maxPages", "maxItems"]);
  assert.ok(visible(fields, { pagination: "page" }).includes("pageStart"));
  // The runtime accepts exactly the offered modes.
  const python = readFileSync(new URL("../../backend/app/http_paging.py", import.meta.url), "utf8");
  const modes = [...python.match(/MODES = \(([^)]*)\)/)[1].matchAll(/'(\w+)'/g)].map(match => match[1]);
  assert.deepEqual(fields[0].options, modes);
  for (const field of fields.filter(item => item.options)) assert.deepEqual(Object.keys(field.optionLabels).sort(), [...field.options].sort());
});

test("SOAP activities offer the WSDL, WS-Security and attachment settings", async () => {
  const { soapContract } = await server.ssrLoadModule("/src/activities/httpContracts.ts");
  for (const service of [true, false]) {
    const contract = soapContract(f, d, service);
    const plain = visible(contract.configuration, {}), secured = visible(contract.configuration, { wsSecurity: "PasswordDigest" });
    for (const key of ["resourceId", "wsdl", "operationName", "validateSoap", "wsSecurity"]) assert.ok(plain.includes(key), key);
    assert.ok(!plain.includes("wsPassword"));
    assert.ok(["wsUsername", "wsPassword", "wsTimestampSeconds"].every(key => secured.includes(key)));
    assert.equal(contract.configuration.find(field => field.key === "wsPassword").secret, true);
    assert.ok(contract.output.some(field => field.key === "attachments"));
    assert.equal(contract.input.some(field => field.key === "attachments.binaryContent"), !service);
  }
});

test("a chosen WSDL operation fills in the request but never the address", async () => {
  const { operationSettings } = await server.ssrLoadModule("/src/WsdlPanel.tsx");
  const operation = { service: "Orders", port: "P", endpoint: "http://x", soapVersion: "1.2", name: "Get", soapAction: "urn:Get" };
  assert.deepEqual(operationSettings(operation, false), { serviceName: "Orders", operationName: "Get", soapVersion: "1.2", soapAction: "urn:Get" });
  assert.deepEqual(operationSettings(operation, true), { serviceName: "Orders", operationName: "Get" });
});

test("new connection secrets are password fields and schemes match the runtime", () => {
  const main = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  for (const key of ["apiKeySecret", "awsSecretAccessKey", "awsSessionToken", "oauthPassword"]) assert.match(main, new RegExp(`key: "${key}"[^\\n]*password: true`), key);
  const dialog = readFileSync(new URL("../src/SharedConnectionDialog.tsx", import.meta.url), "utf8");
  const [server, client] = [...dialog.matchAll(/\["None","Basic"[^\]]*\]/g)].map(match => JSON.parse(match[0]));
  assert.ok(server.includes("API Key") && !server.includes("AWS Signature V4"));
  assert.ok(client.includes("API Key") && client.includes("AWS Signature V4"));
});
