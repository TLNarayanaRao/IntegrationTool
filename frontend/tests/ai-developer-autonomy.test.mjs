import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");
const sources = await Promise.all([read("aiRequestErrors.ts"), read("aiDeveloper.ts")]);
const code = ts.transpileModule(sources.join("\n").replace(/^import .*$/gm, ""), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const {
  developerRequestBody, overridesFromAnswers, ledgerGroups, packageUrl, defaultHardening, HARDENING_OPTIONS,
} = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

const entry = (id, confidence, extra = {}) => ({ id, topic: "Setting", statement: "s", value: "${properties.x}", confidence,
  source: "default", overridable: true, ...extra });

test("hardening is on by default and only sent when something is switched off", () => {
  assert.deepEqual(defaultHardening(), { retries: true, correlationLogging: true, connectionProperties: true });
  assert.deepEqual(HARDENING_OPTIONS.map(option => option.key), ["retries", "correlationLogging", "connectionProperties"]);
  assert.equal(developerRequestBody("new", " Build it please ", { hardening: defaultHardening() }).hardening, undefined);
  const off = { ...defaultHardening(), retries: false };
  assert.deepEqual(developerRequestBody("new", "Build it please", { hardening: off }).hardening, off);
});

test("ledger answers become bounded overrides; unchanged or empty answers are dropped", () => {
  const ledger = [entry("field:a", "low"), entry("field:b", "medium"), entry("plan:x", "medium", { overridable: false }),
    entry("structure:target", "high", { source: "override", value: "Kafka topic t" })];
  const answers = { "field:a": "  SELECT 1  ", "field:b": "${properties.x}", "plan:x": "ignored", "field:c": "" };
  const overrides = overridesFromAnswers(ledger, answers, { "structure:target": "Kafka topic t" });
  assert.deepEqual(overrides, { "field:a": "SELECT 1", "structure:target": "Kafka topic t" });
  assert.equal(overridesFromAnswers(ledger, {}), undefined);
  assert.equal(overridesFromAnswers([entry("field:a", "low")], { "field:a": "x".repeat(5000) })["field:a"].length, 2000);
  const body = developerRequestBody("new", "Build it please", { overrides });
  assert.deepEqual(body.assumption_overrides, overrides);
  assert.equal(developerRequestBody("new", "Build it please", { overrides: {} }).assumption_overrides, undefined);
});

test("low-confidence assumptions are listed first", () => {
  const groups = ledgerGroups([entry("a", "high"), entry("b", "low"), entry("c", "medium"), entry("d", "low")]);
  assert.deepEqual(groups.map(group => [group.confidence, group.entries.map(item => item.id)]),
    [["low", ["b", "d"]], ["medium", ["c"]], ["high", ["a"]]]);
  assert.deepEqual(ledgerGroups(undefined), []);
});

test("the delivery package link is escaped", () => {
  assert.equal(packageUrl("job/1"), "/api/ai/develop/job%2F1/package");
});

test("the autonomy view is lazily loaded and never deploys", async () => {
  const panel = await read("AIDeveloperPanel.tsx");
  assert.match(panel, /lazy\(\(\) => import\("\.\/AIDeveloperAutonomy"\)\)/);
  assert.doesNotMatch(panel, /^import AIDeveloperAutonomy/m);
  const view = await read("AIDeveloperAutonomy.tsx");
  assert.match(view, /Rebuild with my answers/);
  assert.match(view, /Download delivery package/);
  assert.doesNotMatch(view, /\/deploy|method: "POST"/);
});
