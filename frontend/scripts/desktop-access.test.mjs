import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import assert from "node:assert/strict";
import test from "node:test";
import launcher from "../electron/desktop-access.cjs";

test("port announcement survives fragmented stdout and skips invalid announcements", async () => {
  const process = new EventEmitter();
  process.stdout = new PassThrough();
  const ready = launcher.waitForPort(process, new AbortController().signal, 1000);
  process.stdout.write("diagnostic\nMINA_DESKTOP_PORT=70000\nMINA_DESKT");
  process.stdout.end("OP_PORT=49876\r\n");
  assert.equal(await ready, 49876);
});

test("port wait rejects runtime exit and cancellation", async () => {
  const process = new EventEmitter();
  process.stdout = new PassThrough();
  const ready = launcher.waitForPort(process, new AbortController().signal, 1000);
  process.emit("exit", 7);
  await assert.rejects(ready, /code 7/);
  const startup = new AbortController();
  const second = launcher.waitForPort(process, startup.signal, 1000);
  startup.abort();
  await assert.rejects(second, { name: "AbortError" });
});

test("new windows are denied and only web links reach the system browser", () => {
  const contents = new EventEmitter();
  let handler;
  contents.setWindowOpenHandler = value => { handler = value; };
  const opened = [];
  launcher.guardWebContents(contents, url => { opened.push(url); return Promise.resolve(); });
  assert.deepEqual(handler({ url: "https://example.invalid/docs" }), { action: "deny" });
  assert.deepEqual(handler({ url: "file:///C:/Windows/system.ini" }), { action: "deny" });
  assert.deepEqual(handler({ url: "javascript:alert(1)" }), { action: "deny" });
  assert.deepEqual(opened, ["https://example.invalid/docs"]);
  const origins = new Set(["http://127.0.0.1:5173"]);
  launcher.guardNavigation(contents, () => origins, url => { opened.push(url); });
  let stopped = false;
  contents.emit("will-navigate", { preventDefault: () => { stopped = true; } }, "http://127.0.0.1:5173/help");
  assert.equal(stopped, false);
  contents.emit("will-navigate", { preventDefault: () => { stopped = true; } }, "https://example.invalid/away");
  assert.equal(stopped, true);
  assert.equal(opened.at(-1), "https://example.invalid/away");
});

test("IPC is trusted only from the Studio main frame on an app origin", () => {
  const mainFrame = { url: "http://127.0.0.1:49876/" };
  const window = { isDestroyed: () => false, webContents: { mainFrame } };
  const origins = () => new Set(["http://127.0.0.1:49876"]);
  assert.equal(launcher.isTrustedSender({ sender: window.webContents, senderFrame: mainFrame }, window, origins), true);
  assert.equal(launcher.isTrustedSender({ sender: {}, senderFrame: mainFrame }, window, origins), false);
  assert.equal(launcher.isTrustedSender({ sender: window.webContents, senderFrame: { url: mainFrame.url } }, window, origins), false);
  mainFrame.url = "https://example.invalid/";
  assert.equal(launcher.isTrustedSender({ sender: window.webContents, senderFrame: mainFrame }, window, origins), false);
  mainFrame.url = "file:///app/startup.html";
  assert.equal(launcher.isTrustedSender({ sender: window.webContents, senderFrame: mainFrame }, window, origins), false);
  assert.equal(launcher.isTrustedSender({ sender: window.webContents, senderFrame: mainFrame }, window, origins, ["file:///app/startup.html"]), true);
});

test("Studio credential applies only to its renderer API and exact runtime origin", () => {
  const contents = new EventEmitter();
  let interceptor;
  contents.id = 42;
  contents.session = { webRequest: { onBeforeSendHeaders: (_, callback) => { interceptor = callback; } } };
  const origin = "http://127.0.0.1:49876";
  launcher.protectStudioRequests(contents, origin, "owned");
  const token = (url, id = contents.id, initiating, requestHeaders = {}) => {
    let result;
    interceptor({ url, webContentsId: id, initiatorOrigin: initiating, requestHeaders }, headers => { result = headers.requestHeaders; });
    return result[launcher.header];
  };
  assert.equal(token(origin + "/api/projects"), "owned");
  assert.equal(token(origin + "/api/projects", 43), undefined);
  assert.equal(token("http://127.0.0.1:49877/api/projects"), undefined);
  assert.equal(token(origin + "/api/projects", 42, "https://external.invalid"), undefined);
  const redirectHeaders = { "x-mina-desktop-token": "owned" };
  token("https://external.invalid/", 42, origin, redirectHeaders);
  assert.deepEqual(redirectHeaders, {});
  assert.equal(token(origin + "/index.html"), undefined);
  let stopped = false;
  contents.emit("will-navigate", { preventDefault: () => { stopped = true; } }, "http://127.0.0.1:49877/");
  assert.equal(stopped, true);
});

test("runtime stop closes the lifeline and waits for a clean exit", async () => {
  const child = new EventEmitter();
  child.exitCode = null;
  child.signalCode = null;
  child.stdin = new PassThrough();
  let killed = 0;
  child.kill = () => { killed += 1; };
  child.stdin.on("finish", () => { child.exitCode = 0; child.emit("exit", 0); });
  assert.equal(await launcher.stopRuntime(child, 1000), "exited");
  assert.equal(killed, 0);
  assert.equal(await launcher.stopRuntime(child, 1000), "exited");
});

test("runtime stop kills a runtime that ignores the lifeline", async () => {
  const child = new EventEmitter();
  child.exitCode = null;
  child.signalCode = null;
  child.stdin = new PassThrough();
  let killed = 0;
  child.kill = () => { killed += 1; };
  assert.equal(await launcher.stopRuntime(child, 20), "killed");
  assert.equal(killed, 1);
});

test("desktop main process gives the runtime a stdin lifeline and stops it gracefully", async () => {
  const fs = await import("node:fs");
  const source = fs.readFileSync(new URL("../electron/main.cjs", import.meta.url), "utf8");
  assert.match(source, /stdio: \['pipe', 'pipe', 'pipe'\]/);
  assert.match(source, /MINA_PARENT_LIFELINE: 'stdin'/);
  assert.match(source, /app\.on\('will-quit'[\s\S]*stopRuntime\(runtimeProcess/);
  assert.doesNotMatch(source, /runtimeProcess\.kill\(\)/);
  assert.match(source, /guardPermissions\(mainWindow\.webContents\.session, allowedOrigins\)/);
  assert.match(source, /appendBoundedLog\(fs, runtimeLogPath, line\)/);
});

test("runtime output log rolls over instead of growing without bound", async () => {
  const fs = await import("node:fs");
  const os = await import("node:os");
  const path = await import("node:path");
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "mina-log-"));
  try {
    const file = path.join(folder, "runtime-startup.log");
    launcher.appendBoundedLog(fs, file, "a".repeat(80), 100);
    launcher.appendBoundedLog(fs, file, "b".repeat(40), 100);
    assert.equal(fs.readFileSync(file, "utf8"), "b".repeat(40));
    assert.equal(fs.readFileSync(`${file}.1`, "utf8"), "a".repeat(80));
    launcher.appendBoundedLog(fs, path.join(folder, "missing", "x.log"), "c", 100);
  } finally {
    fs.rmSync(folder, { recursive: true, force: true });
  }
});

test("Studio grants only clipboard and file-picker permissions to its own origin", () => {
  let request, check;
  launcher.guardPermissions({
    setPermissionRequestHandler: (handler) => { request = handler; },
    setPermissionCheckHandler: (handler) => { check = handler; },
  }, () => new Set(["http://127.0.0.1:49876"]));
  const ask = (permission, url) => { let granted; request({}, permission, value => { granted = value; }, { requestingUrl: url }); return granted; };
  assert.equal(ask("clipboard-sanitized-write", "http://127.0.0.1:49876/"), true);
  assert.equal(ask("media", "http://127.0.0.1:49876/"), false);
  assert.equal(ask("geolocation", "http://127.0.0.1:49876/"), false);
  assert.equal(ask("clipboard-read", "https://example.invalid/"), false);
  assert.equal(check({}, "clipboard-read", "http://127.0.0.1:49876", {}), true);
  assert.equal(check({}, "notifications", "http://127.0.0.1:49876", {}), false);
  assert.equal(check({}, "clipboard-read", "file://", {}), false);
});
