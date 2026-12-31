import assert from "node:assert/strict";
import { createRequire } from "node:module";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, test } from "node:test";
import { createServer } from "vite";

const require = createRequire(import.meta.url);
const vite = await createServer({ root: path.resolve(import.meta.dirname, ".."), server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const { identifiedFetch, lockedProject, openProjectLock, ProjectLockedError, ProjectLockKeeper } = await vite.ssrLoadModule("/src/projectLocks.ts");

const origin = "http://studio.test";
const locked = { code: "project_locked", projectId: "orders", message: "Open by Anna", openedBy: "Anna", openedAt: "", ownWindow: false };
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const answering = async (answer, action) => {
  const before = globalThis.fetch, calls = [];
  globalThis.fetch = async (url, init) => { calls.push([url, JSON.parse(init.body)]); return answer(url); };
  try { await action(calls); } finally { globalThis.fetch = before; }
};

test("only project requests to the Studio server name the window", async () => {
  const seen = [];
  const send = identifiedFetch(async (input, init) => { seen.push(new Headers(init?.headers)); return json({}); }, origin, () => ({ session: "window.browser", user: "Bén 🙂" }));
  await send("/api/projects/a", { method: "PUT", headers: { "If-Match": "\"1\"" } });
  await send("/api/project-locks/open");
  await send("/api/workspace/projects");
  await send("/api/ai/status");
  await send("https://example.com/api/projects/a");
  assert.deepEqual(seen.map(headers => headers.get("X-MINA-Studio-Session")), ["window.browser", "window.browser", "window.browser", null, null]);
  assert.equal(seen[0].get("If-Match"), "\"1\"");
  assert.equal(decodeURIComponent(seen[0].get("X-MINA-Studio-User")), "Bén 🙂");
});

test("a refused project is told apart from other answers", async () => {
  assert.equal((await lockedProject(json({ detail: locked }, 423))).openedBy, "Anna");
  assert.equal(await lockedProject(json({ detail: locked }, 409)), null);
  assert.equal(await lockedProject(json({ detail: "x" }, 423)), null);
  await answering(() => json({ detail: locked }, 423), async () =>
    assert.rejects(openProjectLock("orders"), error => error instanceof ProjectLockedError && error.locked.projectId === "orders"));
  await answering(() => json({ detail: "The disk is full" }, 500), async () => assert.rejects(openProjectLock("orders"), /disk is full/));
  await answering(() => json({ detail: "Not Found" }, 404), async () => assert.rejects(openProjectLock("orders"), /Restart the Studio server/));
});

test("a lost project is reported once, and again only after it was regained", async () => {
  let ids = ["orders", "bills"], lost = [locked];
  const reports = [], keeper = new ProjectLockKeeper(() => ids, items => reports.push(items.map(item => item.projectId)));
  await answering(() => json({ lost }), async calls => {
    await keeper.refresh(); await keeper.refresh();
    assert.deepEqual(reports, [["orders"]]);
    lost = []; await keeper.refresh();
    lost = [locked]; await keeper.refresh();
    assert.deepEqual(reports, [["orders"], ["orders"]]);
    ids = []; const before = calls.length; await keeper.refresh();
    assert.equal(calls.length, before, "nothing is open, nothing is sent");
  });
});

test("a server that does not answer loses nothing", async () => {
  const keeper = new ProjectLockKeeper(() => ["orders"], () => assert.fail("nothing was lost"));
  await answering(() => { throw new TypeError("offline"); }, () => keeper.refresh());
  await answering(() => json({ detail: "x" }, 500), () => keeper.refresh());
});

test("a project opened again right after closing keeps its lock", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let ids = [];
  const keeper = new ProjectLockKeeper(() => ids, () => {});
  await answering(() => json({}), async calls => {
    keeper.released("orders"); ids = ["Orders"]; t.mock.timers.tick(1500);
    assert.equal(calls.length, 0);
    ids = []; keeper.released("orders"); t.mock.timers.tick(1500);
    assert.deepEqual(calls, [["/api/project-locks/release", { projectIds: ["orders"] }]]);
  });
});

test("the desktop app does not write over a project file another user has open", async () => {
  const { registerExportSave } = require("../electron/save-export.cjs");
  const { createProjectLocks } = require("../electron/projectLocks.cjs");
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "mina-lock-"));
  try {
    const file = path.join(folder, "orders.mpackage");
    fs.writeFileSync(file, "ben");
    const alive = () => true, ben = createProjectLocks({ user: "ben", host: "h", pid: 2, isProcessAlive: alive });
    const anna = createProjectLocks({ user: "anna", host: "h", pid: 1, isProcessAlive: alive });
    ben.acquire(file, "file");
    let save;
    registerExportSave({ handle: (_name, handler) => { save = handler; } }, {}, () => null, { trusted: () => true, isApproved: () => true, approve: () => {},
      lock: target => { const { alreadyHeld } = anna.acquire(target, "file"); return () => { if (!alreadyHeld) anna.release(target); }; } });
    const options = { path: file, bytes: new TextEncoder().encode("anna") };
    await assert.rejects(save({}, options), /already open in MINA Studio by ben/);
    assert.equal(fs.readFileSync(file, "utf8"), "ben");
    ben.release(file);
    await save({}, options);
    assert.equal(fs.readFileSync(file, "utf8"), "anna");
    assert.deepEqual(fs.readdirSync(folder), ["orders.mpackage"], "the lock only lasts while writing");
  } finally { fs.rmSync(folder, { recursive: true, force: true }); }
});
