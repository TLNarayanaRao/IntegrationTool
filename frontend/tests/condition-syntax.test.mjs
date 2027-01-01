import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const read = path => readFile(new URL(path, import.meta.url), "utf8");
const code = ts.transpileModule(await read("../src/conditionSyntax.ts"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { conditionMistake } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
// The engine is tested with the same table, so Problems and Run agree.
const cases = JSON.parse(await read("../../backend/tests/condition_mistakes.json"));

test("operators of other languages are named with the right one", () => {
  for (const [text, hint] of Object.entries(cases.mistakes)) assert.equal(conditionMistake(text), hint, text);
});

test("correct conditions are not reported", () => {
  for (const text of cases.correct) assert.equal(conditionMistake(text), "", text);
});

test("Problems checks transitions and loops", async () => {
  const main = await read("../src/main.tsx");
  assert.match(main, /conditionMistake\(transition\.condition/);
  assert.match(main, /group\.config\.stopCondition/);
});
