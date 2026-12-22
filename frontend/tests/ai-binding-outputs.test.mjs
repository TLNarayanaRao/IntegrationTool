import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../src/ActivityEditor.tsx", import.meta.url), "utf8");

test("AI Build's Kafka and mapper bindings are known output fields", () => {
  // Otherwise the design preview reports "Source field not found" for bindings that work at run time.
  for (const field of ["data", "key", "partition", "offset", "timestamp", "headers"]) assert.ok(source.includes(`d("messages.${field}"`), field);
  assert.match(source, /config\.nativeXmlOutput && config\.includeStructuredDocument/);
  assert.match(source, /path:`structuredDocument\.\$\{field\.path\}`/);
});