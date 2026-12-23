import assert from "node:assert/strict";
import fs from "node:fs";
import { EventEmitter } from "node:events";
import test from "node:test";
import guardModule from "../electron/health-guard.cjs";
import launcher from "../electron/desktop-access.cjs";

const { createHealthGuard, createReloadLimit } = guardModule;

/** A guard on a manual clock: advance(ms) runs the checks due in that time. */
function harness({ probe, restart = async () => {}, ...options }) {
  let time = 1000, id = 0;
  const timers = new Map(), states = [], restarts = [];
  const guard = createHealthGuard({
    probe, onChange: status => states.push(status.state), now: () => time,
    restart: async reason => { restarts.push(reason); await restart(reason); },
    schedule: (run, delay) => { timers.set(++id, { run, at: time + delay }); return id; },
    cancel: key => timers.delete(key), ...options,
  });
  const settle = () => new Promise(resolve => setImmediate(resolve));
  const advance = async ms => {
    const end = time + ms;
    for (;;) {
      const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      timers.delete(due[0]);
      time = Math.max(time, due[1].at);
      due[1].run();
      await settle();
    }
    time = end;
  };
  return { guard, states, restarts, advance, settle, jump: ms => { time += ms; } };
}

test("a healthy or briefly slow runtime is never restarted", async () => {
  let failing = 0;
  const h = harness({ probe: async () => failing-- <= 0 });
  h.guard.start();
  await h.advance(60_000);
  failing = 10; // ten quick failures within ten seconds, then healthy again
  await h.advance(60_000);
  assert.deepEqual(h.restarts, []);
  assert.equal(h.guard.status().state, "ready");
});

test("a runtime that stays unresponsive is restarted once and watched again", async () => {
  let ok = false;
  const h = harness({ probe: async () => ok, restart: async () => { ok = true; } });
  h.guard.start();
  await h.advance(20_000);
  assert.deepEqual(h.restarts, []);
  await h.advance(20_000);
  assert.deepEqual(h.restarts, ["unresponsive"]);
  await h.advance(120_000);
  assert.deepEqual(h.states, ["recovering", "recovered"]);
});

test("a computer waking from sleep does not look frozen", async () => {
  let ok = true;
  const h = harness({ probe: async () => ok });
  h.guard.start();
  await h.advance(5000);
  ok = false;
  await h.advance(5000);
  h.jump(8 * 3600_000);
  ok = true;
  await h.advance(10_000);
  assert.deepEqual(h.restarts, []);
});

test("a crash restarts at once, and repeated crashes stop after the limit", async () => {
  const h = harness({ probe: async () => true });
  h.guard.start();
  for (let i = 0; i < 3; i++) assert.equal(await h.guard.crashed(), true);
  assert.equal(await h.guard.crashed(), false);
  assert.equal(h.restarts.length, 3);
  assert.equal(h.guard.status().state, "failed");
  // The user can still ask for a restart.
  assert.equal(await h.guard.restartNow(), true);
  assert.equal(h.guard.status().state, "recovered");
});

test("a restart that fails is retried within the same limit", async () => {
  const h = harness({ probe: async () => true, restart: async () => { throw new Error("port in use"); } });
  h.guard.start();
  assert.equal(await h.guard.crashed(), false);
  assert.equal(h.restarts.length, 3);
  assert.equal(h.guard.status().state, "failed");
});

test("nothing restarts before start, after stop, or twice at the same time", async () => {
  let release;
  const h = harness({ probe: async () => true, restart: () => new Promise(resolve => { release = resolve; }) });
  assert.equal(await h.guard.crashed(), false);
  h.guard.start();
  const first = h.guard.crashed(), second = h.guard.crashed();
  await h.settle();
  release();
  await Promise.all([first, second]);
  assert.equal(h.restarts.length, 1);
  h.guard.stop();
  assert.equal(await h.guard.crashed(), false);
  assert.equal(h.restarts.length, 1);
});

test("a crashed Studio page is reloaded at most twice in ten minutes", () => {
  let time = 0;
  const may = createReloadLimit(2, 600_000, () => time);
  assert.deepEqual([may(), may(), may()], [true, true, false]);
  time = 700_000;
  assert.equal(may(), true);
});

test("requests carry the current token and none while the runtime is replaced", () => {
  const contents = new EventEmitter();
  let interceptor, token = "first";
  contents.id = 1;
  contents.session = { webRequest: { onBeforeSendHeaders: (_, callback) => { interceptor = callback; } } };
  launcher.protectStudioRequests(contents, "http://127.0.0.1:49876", () => token);
  const sent = () => {
    let headers;
    interceptor({ url: "http://127.0.0.1:49876/api/projects", webContentsId: 1, requestHeaders: {} }, value => { headers = value.requestHeaders; });
    return headers[launcher.header];
  };
  assert.equal(sent(), "first");
  token = "";
  assert.equal(sent(), undefined);
  token = "second";
  assert.equal(sent(), "second");
});

test("the desktop shell uses the new token only after the runtime owns its port", () => {
  const main = fs.readFileSync(new URL("../electron/main.cjs", import.meta.url), "utf8");
  const replace = main.slice(main.indexOf("async function replaceRuntime"), main.indexOf("function guardRuntime"));
  assert.ok(replace.indexOf("waitForPort(") > 0 && replace.indexOf("waitForPort(") < replace.indexOf("runtimeToken = token;"));
  assert.match(main, /app\.on\('before-quit'[\s\S]*healthGuard\?\.stop\(\)/);
});
