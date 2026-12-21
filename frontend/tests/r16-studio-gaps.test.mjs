// Round 16 · Studio gap sweep: small UI fixes checked against the source.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");

test("Project Explorer Refresh reports a failed reload and does not autosave the stored copy back", async () => {
  const main = await source("main.tsx");
  const start = main.indexOf("const explorerRefresh = async () => {");
  assert.ok(start > 0);
  const body = main.slice(start, main.indexOf("const explorerPackagePaths", start));
  assert.match(body, /if \(!response\.ok \|\| !stored\) throw new Error/);
  assert.match(body, /level: "ERROR", message: `Project Explorer could not refresh/);
  assert.match(body, /lastRuntimeWrite\.current = \{ id: refreshed\.id, body: JSON\.stringify\(refreshed\) \}/);
  assert.match(body, /encodeURIComponent\(project\.id\)/);
});

test("Build deployment package closes on Escape, but not while a build or deploy runs", async () => {
  const dialog = await source("PackageDialog.tsx");
  assert.match(dialog, /<ModalLayer className="modal-backdrop" onEscape=\{\(\) => \{ if \(!busy\) onClose\(\); \}\}>/);
});
