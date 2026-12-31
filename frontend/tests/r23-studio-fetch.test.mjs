// "Failed to fetch" is replaced by what it means, for every request the Studio sends to its server.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test, { after } from "node:test";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const { explainedFetch } = await vite.ssrLoadModule("/src/studioFetch.ts");
const origin = "http://127.0.0.1:8787";
const failing = (error = new TypeError("Failed to fetch"), online = true) => explainedFetch(async () => { throw error; }, origin, () => online);

test("a Studio server that does not answer is explained", async () => {
  await assert.rejects(failing()("/api/projects"), error => {
    assert.match(error.message, /^The MINA Studio server is not answering\. .*Try again when the server is running\.$/);
    assert.equal(error.cause.message, "Failed to fetch");
    return error instanceof TypeError;
  });
  await assert.rejects(failing()("/api/projects/p", { method: "PUT" }), /may already have been carried out: check that before you repeat it/);
  await assert.rejects(failing()(new Request(`${origin}/api/x`, { method: "POST" })), /may already have been carried out/);
  await assert.rejects(failing(undefined, false)("/api/x"), /no network connection/);
});

test("cancelled requests, other errors and other addresses are left alone", async () => {
  const aborted = new DOMException("The operation was aborted", "AbortError");
  await assert.rejects(failing(aborted)("/api/x"), error => error === aborted);
  const signal = AbortSignal.abort();
  await assert.rejects(failing()("/api/x", { signal }), /^TypeError: Failed to fetch$/);
  await assert.rejects(failing()("https://other.example/x"), /^TypeError: Failed to fetch$/);
  const answer = { ok: false, status: 409 };
  assert.equal(await explainedFetch(async () => answer, origin)("/api/x"), answer);
});

test("it is installed before any other Studio module runs", async () => {
  assert.match(await readFile(new URL("../src/main.tsx", import.meta.url), "utf8"), /^import "\.\/studioFetch";/);
});
