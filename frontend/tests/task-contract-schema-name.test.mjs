import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../src/ActivityEditor.tsx", import.meta.url), "utf8");

test("Start and End name the schema behind a generated task contract", () => {
  assert.match(source, /const payloadSchema = config\.outputSchemaId/);
  assert.match(source, /payloadSchema \? `\$\{payloadSchema\.name\} \(task contract\)`/);
  assert.match(source, /config\.outputSchema \? JSON\.stringify\(config\.outputSchema\) : payloadSchema\.content/);
});
