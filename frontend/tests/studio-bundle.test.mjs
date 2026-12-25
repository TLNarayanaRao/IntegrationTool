import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { verifyStudioChunks } from "../scripts/verify-studio-chunks.mjs";

test("Studio production chunks stay below 450 kB and optional dialogs load on demand", async () => {
  const root = fileURLToPath(new URL("../", import.meta.url));
  const { output } = await build({ root, logLevel: "error", build: { write: false } });
  const chunks = new Map(output.filter(file => file.type === "chunk").map(file => [file.fileName, file]));
  const entry = [...chunks.values()].find(file => file.isEntry);
  assert.ok(entry);
  const checked = new Set();
  const active = new Set();
  function visit(name) {
    if (checked.has(name)) return;
    assert.ok(!active.has(name), `Circular static dependency at ${name}`);
    const chunk = chunks.get(name);
    assert.ok(chunk, `Missing dependency ${name}`);
    assert.ok(Buffer.byteLength(chunk.code) < 450_000, `${name} exceeds the Studio size budget`);
    active.add(name);
    chunk.imports.forEach(visit);
    active.delete(name);
    checked.add(name);
  }
  visit(entry.fileName);
  const initial = new Set(checked);
  for (const dialog of ["PackageDialog", "DebugToolsDialog", "DeveloperToolDialogs", "ApiBlueprint", "MypyUnitDialog", "ProjectSearchDialog",
    "ExecutionAnalytics", "ExecutionHistory", "ProjectVersionsDialog", "DeploymentExplorer", "DebugTraceDialog", "EventContracts"]) {
    const file = entry.dynamicImports.find(name => chunks.get(name)?.name === dialog);
    assert.ok(file && !initial.has(file), `${dialog} must load only when requested`);
  }
  chunks.forEach(chunk => visit(chunk.fileName));
});

test("the production build rejects missing or incomplete on-demand modules", async t => {
  const dir = await mkdtemp(join(tmpdir(), "mina-renderer-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const files = [
    { type: "chunk", fileName: "index.js", isEntry: true, code: "import('./dialog.js')" },
    { type: "chunk", fileName: "dialog.js", code: "export default 42" },
  ];
  await writeFile(join(dir, "index.js"), files[0].code);
  await assert.rejects(verifyStudioChunks(dir, files), /Cannot read Studio module dialog.js/);
  await writeFile(join(dir, "dialog.js"), "export");
  await assert.rejects(verifyStudioChunks(dir, files), /Incomplete Studio module: dialog.js/);
  await writeFile(join(dir, "dialog.js"), files[1].code);
  await verifyStudioChunks(dir, files);
});
