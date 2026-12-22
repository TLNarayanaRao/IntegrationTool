import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../src/aiUnderstanding.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const {
  cronIsValid, parseRuleValue, ruleLabel, endpointLabel, editUnderstanding, understandingProblems, openAnswers, groupTemplates,
  confidenceLabel, searchTemplates, mappingSummary,
} = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

const base = () => ({
  requirement: "Consume orders from Kafka and load them into Postgres.",
  sources: [{ system: "kafka", details: { topic: "orders" } }],
  destinations: [],
  trigger: { type: "event" },
  rules: [], routes: [], retry: null, onError: [], errorDetails: {}, mappings: [], operations: [], assumptions: [],
  openQuestions: [{ id: "target", question: "Where should the data be delivered?", suggestions: ["Kafka topic"] },
    { id: "schedule", question: "Which schedule?", suggestions: ["every hour"] }],
});

test("cron validation accepts five-field expressions only", () => {
  for (const cron of ["*/15 * * * *", "0 2 * * *", "0 9 * * 1-5", "30 18 1,15 * *", "0 9 1-7 * 1"]) assert.ok(cronIsValid(cron), cron);
  for (const cron of ["", "every day", "* * * *", "0 2 * * * *", "rm -rf /", "0 2 * * MON"]) assert.ok(!cronIsValid(cron), cron);
});

test("rule values are parsed from what the user types", () => {
  assert.equal(parseRuleValue(">", "1000"), 1000);
  assert.equal(parseRuleValue("=", "007"), "007");
  assert.equal(parseRuleValue("=", '"CANCELLED"'), "CANCELLED");
  assert.equal(parseRuleValue("=", "true"), true);
  assert.deepEqual(parseRuleValue("not in", "VOID, DRAFT"), ["VOID", "DRAFT"]);
  assert.equal(parseRuleValue("exists", "anything"), null);
  assert.equal(ruleLabel({ kind: "filter", field: "status", op: "not in", value: ["VOID", "DRAFT"] }), "Keep when status not in VOID, DRAFT");
  assert.equal(ruleLabel({ kind: "validate", field: "id", op: "exists", value: null }), "Reject unless id exists");
});

test("edits are immutable and answered questions stop blocking", () => {
  const original = base();
  let next = editUnderstanding(original, { type: "add-endpoint", list: "destinations", system: "jdbc" });
  assert.equal(original.destinations.length, 0);
  assert.deepEqual(next.destinations, [{ system: "jdbc", details: {} }]);
  assert.deepEqual(next.openQuestions.map(q => q.id), ["schedule"]);
  next = editUnderstanding(next, { type: "set-trigger", trigger: { type: "schedule", cron: "0 * * * *" } });
  assert.deepEqual(next.openQuestions, []);
  next = editUnderstanding(next, { type: "set-trigger", trigger: { type: "event", cron: "0 * * * *" } });
  assert.equal(next.trigger.cron, undefined);
  next = editUnderstanding(next, { type: "add-rule" });
  next = editUnderstanding(next, { type: "set-rule", index: 0, rule: { kind: "filter", field: "country", op: "=", value: "US" } });
  assert.deepEqual(next.rules, [{ kind: "filter", field: "country", op: "=", value: "US" }]);
  next = editUnderstanding(next, { type: "toggle-error", action: "email" });
  assert.deepEqual(next.onError, ["email"]);
  next = editUnderstanding(next, { type: "toggle-error", action: "email" });
  assert.deepEqual(next.onError, []);
  next = editUnderstanding(next, { type: "remove-endpoint", list: "sources", index: 0 });
  assert.equal(next.sources.length, 0);
  assert.equal(original.sources.length, 1);
});

test("problems block the build until the understanding is complete", () => {
  const u = { ...base(), sources: [], destinations: [], trigger: { type: "schedule", cron: "nightly" },
    rules: [{ kind: "filter", field: "bad field!", op: "=", value: 1 }], mappings: [{ source: "a", target: "", transform: null }],
    onError: ["email"], errorDetails: { email: "not-an-email" } };
  const problems = understandingProblems(u);
  assert.equal(problems.length, 5, problems.join("\n"));
  assert.deepEqual(understandingProblems({ ...base(), destinations: [{ system: "jdbc", details: {} }] }), []);
});

test("answers, labels and gallery grouping", () => {
  assert.deepEqual(openAnswers(base().openQuestions, { target: " Snowflake ", schedule: "", other: "x" }), { target: "Snowflake" });
  assert.equal(endpointLabel({ system: "kafka", details: { topic: "orders" } }, [{ id: "kafka", label: "Kafka", kind: "native" }]), "Kafka (topic orders)");
  const groups = groupTemplates([{ id: "a", category: "Files", title: "A" }, { id: "b", category: "APIs", title: "B" }, { id: "c", category: "Files", title: "C" }]);
  assert.deepEqual(groups.map(([name, items]) => [name, items.map(item => item.id)]), [["Files", ["a", "c"]], ["APIs", ["b"]]]);
  assert.equal(confidenceLabel(0.9), "High confidence");
  assert.equal(confidenceLabel(0.3), "Low confidence");
});

test("the understanding UI loads on demand and the gallery uses ModalLayer", async () => {
  const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(main, /React\.lazy\(\(\) => import\("\.\/AIUnderstandingPanel"\)\)/);
  assert.match(main, /deferredDialog\(\(\) => import\("\.\/AIRequirementGallery"\)\)/);
  assert.doesNotMatch(main, /^import .*AIUnderstandingPanel/m);
  const gallery = await readFile(new URL("../src/AIRequirementGallery.tsx", import.meta.url), "utf8");
  assert.match(gallery, /<ModalLayer/);
  assert.match(gallery, /aria-modal="true"/);
  assert.match(gallery, /runtime-modal/);
  const panel = await readFile(new URL("../src/AIUnderstandingPanel.tsx", import.meta.url), "utf8");
  for (const endpoint of ["/api/ai/understand", "/api/ai/understand/answer", "/api/ai/understand/refine", "/api/ai/understand/build"])
    assert.ok(panel.includes(`"${endpoint}"`), endpoint);
});

test("example search matches every word across title, category, systems and text", () => {
  const items = [
    { id: "a", category: "Transformation & mapping", title: "Map orders with an Excel sheet", summary: "Kafka → Google Pub/Sub", requirement: "Consume orders." },
    { id: "b", category: "Files & batch", title: "Nightly file", summary: "SFTP → Snowflake", requirement: "Read the CSV invoices." }];
  const ids = query => searchTemplates(items, query).map(item => item.id);
  assert.deepEqual(ids(""), ["a", "b"]);
  assert.deepEqual(ids("  EXCEL kafka "), ["a"]);
  assert.deepEqual(ids("snowflake"), ["b"]);
  assert.deepEqual(ids("excel snowflake"), []);
});

test("the mapping summary names the workbook, the requested step or a pass-through", () => {
  const u = base();
  assert.match(mappingSummary(u), /pass through/);
  assert.match(mappingSummary({ ...u, transformation: { requested: true, keyword: "convert", formatOnly: false, document: null } }), /“convert”/);
  assert.equal(mappingSummary(u, { files: ["m.xlsx"], workbooks: ["m.xlsx"], mapped: true, total: 3 }), "3 fields mapped from m.xlsx.");
  assert.match(mappingSummary(u, { files: ["m.xlsx"], error: "Workbook row 2" }), /could not be used/);
});

test("checkbox labels in AI Build are not squeezed by the dialog's text-box style", async () => {
  const css = await readFile(new URL("../src/popup-enhancements.css", import.meta.url), "utf8");
  assert.match(css, /\.runtime-modal input:is\(\[type="checkbox"\], \[type="radio"\]\) \{[^}]*width: 16px/);
  const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(main, /<AIUnderstandingPanel[\s\S]{0,400}?design_assets: await readAIDesignFiles\(designFiles\)/);
});