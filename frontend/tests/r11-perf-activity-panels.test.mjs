// Round 11 performance guard: the activity editor is split into two chunks so
// the activity-editor chunk stays under the 450 kB per-chunk budget while new
// activities are added (447.8 kB before the split, 417.9 kB after).
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "vite";

const read = name => readFile(new URL(`../${name}`, import.meta.url), "utf8");

test("activity panels never import the activity editor (no chunk cycle)", async () => {
  const panels = await read("src/ActivityPanels.tsx");
  assert.ok(!/from\s+["']\.\/ActivityEditor["']/.test(panels));
  const editor = await read("src/ActivityEditor.tsx");
  assert.match(editor, /from "\.\/ActivityPanels"/);
  for (const name of ["CallTaskRoutingEditor", "CatchAIEditor", "SchedulerEditor", "ScriptTransformScriptEditor", "ScriptTransformTestEditor", "TransformPoliciesEditor"]) {
    assert.ok(!new RegExp(`\\nfunction ${name}\\(`).test(editor), `${name} is defined in ActivityPanels.tsx only`);
    assert.match(panels, new RegExp(`export function ${name}\\(`));
  }
});

test("activity-panels is its own chunk, grouped before activity-editor", async () => {
  const config = await read("vite.config.ts");
  const panels = config.indexOf('name: "activity-panels"'), editor = config.indexOf('name: "activity-editor"');
  assert.ok(panels > 0 && editor > panels, "a codeSplitting group also captures its dependencies, so panels must be listed first");
  const root = fileURLToPath(new URL("../", import.meta.url));
  const { output } = await build({ root, logLevel: "error", build: { write: false } });
  const chunks = output.filter(file => file.type === "chunk");
  const named = name => chunks.find(chunk => chunk.name === name);
  assert.ok(named("activity-panels"), "activity-panels chunk exists");
  assert.ok(named("activity-editor"));
  assert.ok(!named("activity-editor").moduleIds.some(id => /ActivityPanels\.tsx$/.test(id)));
});
