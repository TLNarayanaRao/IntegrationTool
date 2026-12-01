import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const filename = new URL("../src/TransitionConditionEditor.tsx", import.meta.url);
const source = ts.createSourceFile(filename.pathname, await readFile(filename, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const extract = name => source.statements.find(node => node.name?.text === name).getText(source);
const code = ts.transpileModule(["insertConditionOperand", "renameTransitionReference"].map(extract).join("\n"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { insertConditionOperand, renameTransitionReference } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

test("transition operands replace the selected text and preserve typed constants", () => {
  const expression = "add(PLACEHOLDER, 2) > 0";
  assert.deepEqual(insertConditionOperand(expression, "${last.amount}", 4, 15), {
    value: "add(${last.amount}, 2) > 0", caret: 18,
  });
  assert.deepEqual(insertConditionOperand(" = 2", "__mina_constant__:0", 0, 0), { value: "0 = 2", caret: 1 });
  assert.deepEqual(insertConditionOperand("true = ", '__mina_constant__:"true"', 7, 7), { value: 'true = "true"', caret: 13 });
});

test("renaming an activity updates condition references and preserves literal text", () => {
  const input = 'contains(${activities.reader-1.output.orders[1]}, "${Read.status}") and ${Read[1].count} = 2';
  const expected = 'contains(${activities.Load.output.orders[1]}, "${Read.status}") and ${Load[1].count} = 2';
  assert.equal(renameTransitionReference(input, "reader-1", "Read", "Load"), expected);
});
