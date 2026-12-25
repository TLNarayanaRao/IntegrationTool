import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test, { after, before } from "node:test";
import { createServer } from "vite";

const read = path => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const OPERATIONS = ["store_message", "take_message", "settle_message", "find_changes", "confirm_changes", "golden_match", "golden_get", "mcp_server"];
const f = (key, label, type = "text", help = "") => ({ key, label, type, help });
const d = (key, label, type = "string", required = false, help = "") => ({ key, label, type, required, help });
let vite, load;
before(async () => {
  vite = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom", logLevel: "error" });
  load = path => vite.ssrLoadModule(path);
});
after(() => vite.close());

test("every activity has a complete contract, palette entry, icon, help and AI catalog entry", async () => {
  const contracts = (await load("/src/activities/messageStores.ts")).messageStoreContracts(f, d);
  assert.deepEqual(Object.keys(contracts).sort(), [...OPERATIONS].sort());
  const main = read("src/main.tsx"), help = read("src/activityDocumentation.ts"), catalog = read("../backend/app/ai_activity_catalog.json");
  for (const [operation, contract] of Object.entries(contracts)) {
    for (const field of [...contract.configuration, ...contract.input, ...contract.output]) assert.ok(field.help?.length > 15, `${operation}.${field.key}`);
    assert.equal(new Set(contract.errors.map(item => item.type)).size, contract.errors.length, operation);
    const icon = main.match(new RegExp(`operation: "${operation}"[^}]*?([\\w-]+\\.svg)`))?.[1];
    assert.ok(icon && existsSync(new URL(`../src/assets/activity-icons/${icon}`, import.meta.url)), operation);
    assert.match(help, new RegExp(`\\b${operation}: \\{ summary`));
    assert.match(catalog, new RegExp(`"operation": ?"${operation}"`));
  }
});

const activity = (id, type, config = {}) => ({ id, name: id, type, config, position: { x: 0, y: 0 } });
const task = (id, name, kind, activities) => ({ id, name, kind, package_path: "Orders", activities, transitions: [], groups: [] });
const project = () => ({
  id: "p", name: "p", active_environment: "local", properties: { local: [] }, resources: [], schemas: [], custom_functions: [], libraries: [],
  tasks: [
    task("agent", "Agent", "starter", [activity("mcp", "basic", { operation: "mcp_server", mcpTools: "Find-Order | find | Finds | an order\n\nOrders/Cancel" })]),
    task("t1", "Find-Order", "subtask", []), task("t2", "Cancel", "subtask", []), task("t3", "Other", "subtask", []),
  ],
});

test("Sub Tasks offered as MCP tools count as used when they are deleted or renamed", async () => {
  const { projectReferences } = await load("/src/projectSearch.ts");
  const { pinTaskCalls, mapMcpTools } = await load("/src/studioObjectName.ts");
  const { callMap } = await load("/src/callMap.ts");
  const value = project();
  for (const id of ["t1", "t2"]) assert.equal(projectReferences(value, { kind: "task", id }).length, 1, id);
  assert.equal(projectReferences(value, { kind: "task", id: "t3" }).length, 0);
  const pinned = pinTaskCalls(value.tasks, "t1");
  assert.equal(pinned[0].activities[0].config.mcpTools, "t1 | find | Finds | an order\n\nOrders/Cancel");
  assert.equal(mapMcpTools("a$ | x", () => "$&"), "$& | x");
  const map = callMap(value.tasks);
  assert.equal(map.unreached, 1);
  assert.equal(map.missing, 0);
});

test("a fail store is required only when the last attempt moves the message", async () => {
  const { activityMappingIssues } = await load("/src/ActivityEditor.tsx");
  const issues = failAction => activityMappingIssues(activity("take", "basic", { operation: "take_message", storeName: "out", failAction }),
    task("t", "T", "starter", []), [], [], []).map(item => item.path);
  assert.deepEqual(issues("deactivate"), []);
  assert.deepEqual(issues("move"), ["failStore"]);
});

test("HTTP Client connections offer backup endpoints and listeners do not", () => {
  const main = read("src/main.tsx");
  for (const key of ["backupUrls", "loadBalancing", "failoverStatusCodes", "suspendSeconds", "suspendFactor", "suspendMaximumSeconds"]) {
    const line = main.split("\n").find(row => row.includes(`key: "${key}"`));
    assert.ok(line?.includes('connectorMode !== "server"') && line.includes("help:"), key);
  }
});
