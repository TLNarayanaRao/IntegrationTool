import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const read = name => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");
const compiled = ts.transpileModule(read("aiApplyBlockers.ts"), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { aiApplyBlockers } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`);

const ready = { newProject: true, templateMode: false, hasName: true, hasTemplateStarter: false, requirementLength: 80, workbookOnly: false,
  explaining: false, hasPreview: true, stale: false, sampleFailures: 0, ruleTestFailures: 0, partial: false, accepted: false, openChecks: 0 };
const targets = change => aiApplyBlockers({ ...ready, ...change }).map(item => item.target);

test("AI Build names every step that keeps Create project unavailable", () => {
  assert.deepEqual(targets({}), []);
  assert.deepEqual(targets({ partial: true, openChecks: 2 }), ["accept"]);
  assert.match(aiApplyBlockers({ ...ready, partial: true, openChecks: 2 })[0].text, /Review 2 open checks/);
  assert.deepEqual(targets({ partial: true, accepted: true }), []);
  assert.deepEqual(targets({ sampleFailures: 1, ruleTestFailures: 2, partial: true }), ["samples", "rule-tests", "accept"]);
  assert.deepEqual(targets({ hasPreview: false, hasName: false, requirementLength: 0 }), ["name", "requirement"]);
  assert.deepEqual(targets({ hasPreview: false }), ["generate"]);
  assert.deepEqual(targets({ hasPreview: false, explaining: true }), ["understanding"]);
  assert.deepEqual(targets({ hasPreview: false, workbookOnly: true, requirementLength: 0 }), ["workbook"]);
  assert.deepEqual(targets({ hasPreview: false, fieldIssue: true }), ["rule-field"]);
  assert.deepEqual(targets({ templateMode: true, hasPreview: false }), ["starter"]);
});

test("every step the footer links to exists in the dialog", () => {
  const main = read("main.tsx");
  for (const target of ["name", "starter", "requirement", "workbook", "generate", "understanding", "samples", "rule-tests", "accept", "rule-field", "sample-files"])
    assert.equal(main.split(`data-ai-step="${target}"`).length, 2, target);
});

test("a failed rule test offers the schema fields and rebuilds with the choice", () => {
  const main = read("main.tsx"), picker = read("AIRuleFields.tsx"), panel = read("AIUnderstandingPanel.tsx");
  assert.match(main, /choices=\{preview\.proposal\.sourceFields \?\? \[\]\}/);
  assert.match(main, /rule_fields: ruleFields\.current,/);
  assert.equal(main.split("rule_fields: ruleFields.current })").length, 3); // understanding panel and developer
  assert.match(main, /if \(preview\?\.explained\) setPanelBuild/);
  assert.match(panel, /if \(rebuild\) void buildAgain\.current\(\)/);
  assert.match(picker, /Use these fields and test again/);
});
