import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const main = fs.readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");

test("AI Build gives up on a silent design file inspection and offers another try", () => {
  const effect = main.slice(main.indexOf("const inspect = async () => {") - 400, main.indexOf("void inspect();") + 300);
  assert.match(effect, /timedOut = true; controller\.abort\(\)/);
  assert.match(effect, /if \(timedOut \|\| !controller\.signal\.aborted\) setInspection\(/);
  assert.match(effect, /window\.clearTimeout\(timer\); controller\.abort\(\)/);
  assert.match(effect, /inspectAttempt\]\)/);
  assert.match(main, /setInspectAttempt\(count => count \+ 1\)[^]{0,40}Try again<\/button>/);
});

test("the root pickers say when the roots are still being read", () => {
  assert.match(main, /fileOptions \? "Infer from requirement or single root" : "Reading root elements…"/);
});
