// Round 11 performance guard: task validation walks reachability through a
// source index. Scanning every transition for each visited activity took
// 119 ms on a 5,000-activity task; the indexed walk takes 1.4 ms.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

test("validateTaskDefinition indexes transitions by source before the reachability walk", async () => {
  const source = await readFile(new URL("../src/main.tsx", import.meta.url), "utf8");
  const ast = ts.createSourceFile("main.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const statement = ast.statements.find(item => ts.isVariableStatement(item)
    && item.declarationList.declarations.some(declaration => declaration.name.getText(ast) === "validateTaskDefinition"));
  assert.ok(statement, "validateTaskDefinition exists");
  const body = statement.getText(ast);
  const walk = body.slice(body.indexOf("const reachable = new Set(startIds)"), body.indexOf("is not on an executable path"));
  assert.ok(walk.length > 0);
  assert.match(walk, /const outgoing = new Map/);
  assert.doesNotMatch(walk, /queue\.shift\(\)/, "Array.shift is O(n) per visit");
  assert.doesNotMatch(walk, /task\.transitions\.filter\(\(?transition\)? => transition\.source === current\)/);
});
