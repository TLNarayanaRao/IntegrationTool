import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../src/aiInsights.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const insights = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
const dialog = await readFile(new URL("../src/AIInsightsDialog.tsx", import.meta.url), "utf8");
const css = await readFile(new URL("../src/ai-insights.css", import.meta.url), "utf8");
const main = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");

test("every insight tab has an endpoint under /api/ai/insights", () => {
  assert.deepEqual(insights.INSIGHT_TABS.map(tab => tab.id), ["explain", "criteria", "impact", "estimate", "fix", "document"]);
  for (const tab of insights.INSIGHT_TABS) assert.match(insights.insightEndpoint[tab.id], /^\/api\/ai\/insights\/\w+$/);
});

test("request bodies carry only what each insight needs", () => {
  const project = { name: "p", tasks: [] };
  assert.deepEqual(insights.insightRequestBody("explain", project, "", {}), { project, project_id: undefined });
  assert.deepEqual(insights.insightRequestBody("impact", project, "id-1", { field: "  customer.id " }),
    { project, project_id: "id-1", field: "customer.id" });
  assert.equal(insights.insightRequestBody("estimate", project, undefined, { messagesPerDay: -5 }).messages_per_day, 0);
  assert.equal(insights.insightRequestBody("estimate", project, undefined, { messagesPerDay: Number.NaN }).messages_per_day, 10000);
  const fix = insights.insightRequestBody("fix", project, undefined, { fault: "x", useRecentLogs: true });
  // Recent logs need a saved project id.
  assert.equal(fix.use_recent_logs, false);
  assert.equal(fix.environment, "local");
  assert.equal(insights.insightRequestBody("fix", project, "id-1", { useRecentLogs: true, environment: "dev" }).use_recent_logs, true);
  assert.equal(insights.insightRequestBody("document", project, undefined, { requirement: "r".repeat(30000) }).requirement.length, 20000);
});

test("blockers explain why an insight cannot run", () => {
  assert.equal(insights.insightBlocker("explain", {}, false, false), "Open a project first.");
  assert.equal(insights.insightBlocker("explain", {}, true, false), "");
  assert.match(insights.insightBlocker("criteria", { requirement: " " }, true, false), /requirement/);
  assert.match(insights.insightBlocker("impact", { field: "${input.x}" }, true, false), /Name a field/);
  assert.equal(insights.insightBlocker("impact", { field: "customer.address.city" }, true, false), "");
  assert.match(insights.insightBlocker("fix", { fault: "" }, true, false), /save the project/);
  assert.equal(insights.insightBlocker("fix", { useRecentLogs: true }, true, true), "");
});

test("formatting helpers", () => {
  assert.equal(insights.formatLatency(335), "335 ms");
  assert.equal(insights.formatLatency(2500), "2.5 s");
  assert.equal(insights.formatLatency(291335), "4.9 min");
  assert.equal(insights.formatCount(null), "on demand");
  assert.equal(insights.formatCount(30000), "30,000");
  assert.equal(insights.documentFileName("Orders to ERP-design.md"), "Orders-to-ERP-design.md");
  assert.equal(insights.documentFileName("../../evil"), "..-..-evil.md");
  assert.equal(insights.documentFileName(""), "integration.md");
});

test("the dialog uses ModalLayer, closes on Escape and keeps controls reachable", () => {
  assert.match(dialog, /import ModalLayer from "\.\/ModalLayer"/);
  assert.match(dialog, /<ModalLayer onEscape=\{onClose\}>/);
  assert.match(dialog, /aria-label="Close project insights"/);
  assert.match(dialog, /<footer>[\s\S]*onClick=\{onClose\}/);
  // The body scrolls; header, tabs and footer do not.
  assert.match(css, /\.ai-insights-dialog \{[^}]*height: min\(760px, calc\(100dvh - 24px\)\)/);
  assert.match(css, /main\.ai-insights-body \{[^}]*overflow: auto/);
  // Must out-rank the shared ".runtime-modal main" two-column grid.
  assert.match(css, /\.runtime-modal\.ai-insights-dialog main\.ai-insights-body \{[^}]*display: flex/);
  assert.match(css, /\.ai-insights-dialog > header, \.ai-insights-dialog > footer \{[^}]*flex: none/);
  assert.match(css, /@media \(max-height: 520px\)/);
});

test("the AI Build dialog opens project insights for an existing project", () => {
  assert.match(main, /const AIInsightsDialog = deferredDialog\(\(\) => import\("\.\/AIInsightsDialog"\)\)/);
  assert.match(main, /\{!newProject && <button[^>]*onClick=\{\(\) => setInsights\(true\)\}/);
  assert.match(main, /\{insights && <AIInsightsDialog project=\{project\}/);
});
