import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";

const main = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8").replace(/\r\n/g, "\n");
const line = main.split("\n").find(text => text.includes("const knownState = ")).replace("(key: string)", "(key)");
const known = (shown, attempt, key) => new Function("shownState", "executionAttempt", "key", `${line}\nreturn knownState(key);`)({current:shown}, {current:attempt}, key);

test("only the state that is on the screen is named as known", () => {
  const shown = {key:"run:p", token:"a/b", attempt:3};
  assert.equal(known(shown, 3, "run:p"), "a%2Fb");
  assert.equal(known(shown, 3, "run:other"), "");
  assert.equal(known({key:"run:p", attempt:3}, 3, "run:p"), "", "a state without a token is always loaded");
  assert.equal(known({key:""}, 3, "run:p"), "");
});

test("a new Run, Debug or Stop clears the screen, so the state is loaded again", () => {
  assert.equal(known({key:"run:p", token:"a", attempt:3}, 4, "run:p"), "");
});

test("every refresh names the known state and keeps the screen when nothing changed", () => {
  assert.equal(main.match(/known=\$\{known/g).length, 3);
  assert.equal(main.match(/if \(response\.status === 204\) return;/g).length, 2);
  assert.match(main, /shownState\.current = \{key:""\};\n\s+void fetch\(`[^`]+\/active-execution`/, "another project starts with nothing known");
  assert.match(main, /selectedBatchTask\.current = id; setBatchTaskId\(id\); shownState\.current = \{key:""\};/);
});
