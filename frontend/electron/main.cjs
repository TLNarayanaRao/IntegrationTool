const { app, BrowserWindow, dialog, ipcMain, Menu, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const crypto = require('node:crypto');
const { pathToFileURL } = require('node:url');
const { performance } = require('node:perf_hooks');
const {
  header, waitForPort, protectStudioRequests, isExternalWebUrl, guardWebContents, guardNavigation, isTrustedSender,
  stopRuntime, appendBoundedLog, guardPermissions,
} = require('./desktop-access.cjs');
const { registerExportSave } = require('./save-export.cjs');
const { createProjectLocks } = require('./projectLocks.cjs');
const { createHealthGuard, createReloadLimit } = require('./health-guard.cjs');

// One user at a time per shared project folder or project file.
const projectLocks = createProjectLocks();
setInterval(() => {
  const lost = projectLocks.heartbeat();
  if (!lost.length) return;
  console.warn(`[mina] Project lock no longer held for: ${lost.map((item) => item.target).join(', ')}`);
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('mina:project-lock-lost', lost);
}, 60 * 1000).unref();

const desktopStarted = performance.now();
let mainWindow;
let rendererReady = false;
let runtimeReady = false;
// Origins the Studio window may load and that may call the IPC bridge. They
// are known once the runtime announces its port (and, in development, the
// Vite dev server URL).
const appOrigins = new Set();
const allowedOrigins = () => appOrigins;
const startupPageUrl = pathToFileURL(path.join(__dirname, 'startup.html')).href;
const openExternal = (url) => (isExternalWebUrl(url) ? shell.openExternal(url) : Promise.resolve());
const trusted = (event, { startupPage = false } = {}) =>
  isTrustedSender(event, mainWindow, allowedOrigins, startupPage ? [startupPageUrl] : []);
const requireTrusted = (event, label = 'Studio desktop request') => {
  if (!trusted(event)) throw new Error(`Untrusted ${label}`);
};
// Paths the main process obtained from a native dialog during this session.
// The renderer may name only these as write destinations or artifact roots.
const pathKey = (value) => {
  const resolved = path.resolve(String(value));
  return process.platform === 'win32' ? resolved.toLowerCase() : resolved;
};
const writablePaths = new Set();
const projectFolders = new Set();
const codeArtifacts = new Set();
const fileAccess = {
  trusted: (event) => trusted(event),
  approve: (value) => { if (value) writablePaths.add(pathKey(value)); return value; },
  isApproved: (value) => typeof value === 'string' && !!value && writablePaths.has(pathKey(value)),
  // Held while a project file is written; a file that is open in this Studio stays locked.
  lock: (value) => {
    const { alreadyHeld } = projectLocks.acquire(value, 'file');
    return () => { if (!alreadyHeld) projectLocks.release(value); };
  },
};
const approveProjectFolder = (value) => { fileAccess.approve(value); projectFolders.add(pathKey(value)); return value; };
app.on('web-contents-created', (_event, contents) => guardWebContents(contents, openExternal));
const startup = new AbortController();
const startupStages = ['Starting local runtime', 'Waiting for runtime health check', 'Loading Studio designer', 'Studio and runtime ready'];
let startupStatus = { step: 0, total: startupStages.length - 1, label: startupStages[0], elapsedMs: 0, failed: false, timings: [] };
function publishStartup(step, failed = false, label = startupStages[step]) {
  const elapsedMs = Math.round(performance.now()-desktopStarted);
  const timings = step > startupStatus.step
    ? [...startupStatus.timings, {label:startupStages[startupStatus.step], durationMs:elapsedMs-startupStatus.elapsedMs}]
    : startupStatus.timings;
  startupStatus = {step,total:startupStages.length-1,label,elapsedMs,failed,timings};
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('mina:startup-status', startupStatus);
}
ipcMain.handle('mina:get-startup-status', event => {
  if (!trusted(event, { startupPage: true })) throw new Error('Untrusted startup status request');
  return startupStatus;
});
ipcMain.handle('mina:app-info', (event) => {
  requireTrusted(event, 'application information request');
  return { version: app.getVersion(), platform: process.platform, packaged: app.isPackaged };
});
// Studio's page origin includes the runtime's port, which Windows assigns anew
// on every launch, so browser localStorage would start empty each time and
// fonts, theme and remembered save folders would be lost. The preload keeps a
// copy here, in the user's own profile, and restores it before Studio starts.
const rendererStorageLimit = 8 * 1024 * 1024;
const rendererStoragePath = () => path.join(app.getPath('userData'), 'studio-preferences.json');
let rendererStorageCache;
function readRendererStorage() {
  if (rendererStorageCache) return rendererStorageCache;
  try {
    const value = JSON.parse(fs.readFileSync(rendererStoragePath(), 'utf8'));
    rendererStorageCache = value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch { rendererStorageCache = {}; }
  return rendererStorageCache;
}
ipcMain.on('mina:renderer-storage-load', (event) => {
  event.returnValue = trusted(event) ? readRendererStorage() : {};
});
ipcMain.on('mina:renderer-storage-save', (event, snapshot) => {
  if (!trusted(event) || !snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) return;
  const entries = Object.entries(snapshot).filter(([key, value]) => typeof key === 'string' && typeof value === 'string');
  const text = JSON.stringify(Object.fromEntries(entries));
  if (text.length > rendererStorageLimit) return;
  rendererStorageCache = Object.fromEntries(entries);
  const target = rendererStoragePath();
  const temporary = `${target}.${process.pid}.tmp`;
  try {
    fs.writeFileSync(temporary, text, 'utf8');
    fs.renameSync(temporary, target);
  } catch { try { fs.rmSync(temporary, { force: true }); } catch { /* Preferences must not block Studio. */ } }
});
// Transport groups to show. null means every group: development builds and
// installs that never made a choice. Sources, first found wins:
//  1. resources/palette-groups.json, written by the Windows installer into the
//     read-only install folder (an administrator's machine-wide choice);
//  2. /etc/mina-studio/palette-groups.json on Linux and macOS, for
//     administrators and package managers (the .app and AppImage are read-only);
//  3. palette-groups.json in the user's Studio data folder, written by
//     Studio's own Transports dialog on macOS and Linux.
const GROUPS_FILE = 'palette-groups.json';
const adminGroupFiles = () => [
  path.join(process.resourcesPath, GROUPS_FILE),
  ...(process.platform === 'win32' ? [] : [path.join('/etc', 'mina-studio', GROUPS_FILE)]),
];
const userGroupFile = () => path.join(app.getPath('userData'), GROUPS_FILE);
function readGroupFile(file) {
  try {
    const value = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (value && Array.isArray(value.installed)) return value.installed.filter((name) => typeof name === 'string');
  } catch { /* Missing or unreadable: try the next source. */ }
  return undefined;
}
let installedGroupsCache;
function installedPaletteGroups() {
  if (installedGroupsCache !== undefined) return installedGroupsCache;
  installedGroupsCache = null;
  if (!app.isPackaged) return installedGroupsCache;
  for (const file of [...adminGroupFiles(), userGroupFile()]) {
    const groups = readGroupFile(file);
    if (groups) { installedGroupsCache = groups; break; }
  }
  return installedGroupsCache;
}
/** Whether this user may change the transport choice (no administrator choice applies). */
const groupsUserManaged = () => app.isPackaged && process.platform !== 'win32'
  && adminGroupFiles().every((file) => readGroupFile(file) === undefined);
ipcMain.on('mina:installed-groups', (event) => {
  event.returnValue = trusted(event) ? installedPaletteGroups() : null;
});
ipcMain.on('mina:groups-user-managed', (event) => {
  event.returnValue = trusted(event) ? groupsUserManaged() : false;
});
ipcMain.handle('mina:set-installed-groups', (event, groups) => {
  if (!trusted(event)) throw new Error('Untrusted sender.');
  if (!groupsUserManaged()) throw new Error('Transports are chosen by MINA Studio setup on this computer.');
  if (groups !== null && !(Array.isArray(groups) && groups.length <= 100 && groups.every((name) => typeof name === 'string' && name.length <= 80))) {
    throw new Error('Invalid transport selection.');
  }
  const file = userGroupFile();
  if (groups === null) fs.rmSync(file, { force: true });
  else {
    const temporary = `${file}.${process.pid}.tmp`;
    fs.writeFileSync(temporary, JSON.stringify({ version: 1, installed: groups }), 'utf8');
    fs.renameSync(temporary, file);
  }
  installedGroupsCache = undefined;
  return installedPaletteGroups();
});
let runtimeProcess;
let runtimeStartupError;
let runtimeLogPath;
let windowCloseApproved = false;
let studioPageLoaded = false;
let closeRequestTimer;
const closeAcknowledgeTimeoutMs = 5000;
const utilityFiles = new Map();

// Ask the renderer to resolve unsaved work. If it does not acknowledge the
// request in time (crashed script, hung page or missing listener), the close
// is allowed so the user is never trapped in an unclosable window.
function requestRendererClose() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (closeRequestTimer) return;
  closeRequestTimer = setTimeout(() => {
    closeRequestTimer = undefined;
    if (!mainWindow || mainWindow.isDestroyed() || windowCloseApproved) return;
    windowCloseApproved = true;
    rendererReady = false;
    mainWindow.close();
  }, closeAcknowledgeTimeoutMs);
  try {
    mainWindow.webContents.send('mina:request-window-close');
  } catch {
    clearTimeout(closeRequestTimer);
    closeRequestTimer = undefined;
    windowCloseApproved = true;
    mainWindow.close();
  }
}
ipcMain.on('mina:window-close-acknowledged', (event) => {
  if (!trusted(event)) return;
  clearTimeout(closeRequestTimer);
  closeRequestTimer = undefined;
});

const logTail = (filePath, maximum = 12000) => {
  try {
    const value = fs.readFileSync(filePath, 'utf8');
    return value.slice(Math.max(0, value.length - maximum)).trim();
  } catch {
    return '';
  }
};

const healthReady = (port, executable, signal, token, timeoutMs = 120000) => new Promise((resolve, reject) => {
  const deadline = performance.now() + timeoutMs;
  const fastPollUntil = performance.now() + 2000;
  let complete = false;
  let timer, pendingRequest;
  const abort = () => finish(signal.reason);
  const finish = (error) => {
    if (complete) return;
    complete = true;
    clearTimeout(timer);
    pendingRequest?.destroy();
    signal.removeEventListener('abort', abort);
    if (!error) return resolve();
    if (signal.aborted) return reject(signal.reason);
    const details = logTail(runtimeLogPath);
    const message = [
      error,
      `Runtime executable: ${executable}`,
      `Startup log: ${runtimeLogPath}`,
      details ? `\nLast runtime output:\n${details}` : (process.platform === 'win32'
        ? '\nThe runtime produced no output. Check antivirus quarantine and Windows Event Viewer.'
        : process.platform === 'darwin'
          ? '\nThe runtime produced no output. Check Console.app and Privacy & Security for a blocked or quarantined file.'
          : '\nThe runtime produced no output. Check the system journal (journalctl) and that the install folder is executable.'),
    ].join('\n');
    reject(new Error(message));
  };
  const retry = () => {
    if (complete) return;
    if (runtimeStartupError) return finish(`The MINA runtime could not start: ${runtimeStartupError.message}`);
    if (runtimeProcess && runtimeProcess.exitCode !== null) return finish(`The MINA runtime exited during startup with code ${runtimeProcess.exitCode}.`);
    if (performance.now() >= deadline) return finish(`The MINA runtime did not become ready on 127.0.0.1:${port} within ${Math.round(timeoutMs / 1000)} seconds.`);
    timer = setTimeout(probe, performance.now() < fastPollUntil ? 100 : 250);
  };
  const probe = () => {
    if (complete) return;
    let retried = false;
    const retryOnce = () => {
      if (retried) return;
      retried = true;
      retry();
    };
    const request = pendingRequest = http.get(`http://127.0.0.1:${port}/api/health`, { headers: token ? { [header]: token } : {} }, (response) => {
      response.resume();
      if (response.statusCode === 200) response.once('end', () => finish());
      else retryOnce();
    });
    request.on('error', retryOnce);
    request.setTimeout(1000, () => request.destroy(new Error('Runtime health probe timed out')));
  };
  if (signal.aborted) abort();
  else { signal.addEventListener('abort', abort, {once:true}); probe(); }
});

function recordStartup(stage, at = performance.now()) {
  if (!runtimeLogPath) return;
  const elapsed = Math.round(at - desktopStarted);
  try {
    fs.appendFileSync(runtimeLogPath, `[${new Date().toISOString()}] [startup] ${stage}: +${elapsed} ms\n`);
  } catch { /* Timing diagnostics must not block launch. */ }
}

function startRuntime(port, token, restarted = false) {
  runtimeStartupError = undefined;
  const logDirectory = path.join(app.getPath('userData'), 'logs');
  fs.mkdirSync(logDirectory, { recursive: true });
  runtimeLogPath = path.join(logDirectory, 'runtime-startup.log');
  const environment = {
    ...process.env,
    MINA_PORT: String(port),
    MINA_DATA_DIR: path.join(app.getPath('userData'), 'workspace-data'),
    MINA_LOG_LEVEL: process.env.MINA_LOG_LEVEL || 'warning',
    // Run/Debug HTTP listeners without a configured host stay on loopback, so
    // a developer's test endpoints on a shared host are not open to the network.
    MINA_DEFAULT_LISTENER_HOST: process.env.MINA_DEFAULT_LISTENER_HOST || '127.0.0.1',
    MINA_BUILD_VERSION: app.getVersion(),
    PYTHONUTF8: '1',
    // The runtime stops itself when this process closes its standard input,
    // including when Studio crashes, so it never outlives the desktop shell.
    MINA_PARENT_LIFELINE: 'stdin',
  };
  if (token) environment.MINA_DESKTOP_TOKEN = token;
  else delete environment.MINA_DESKTOP_TOKEN;
  let executable;
  let args = [];
  let cwd;
  if (app.isPackaged) {
    executable = path.join(process.resourcesPath, 'runtime', 'MINARuntime', process.platform === 'win32' ? 'MINARuntime.exe' : 'MINARuntime');
    // Relative paths in projects (SQLite URLs, file activities) resolve here:
    // the user's own data folder, never the read-only install folder that
    // every user of a shared host would otherwise share.
    cwd = environment.MINA_DATA_DIR;
    fs.mkdirSync(cwd, { recursive: true });
  } else {
    const root = path.resolve(__dirname, '..', '..');
    const windowsPython = path.join(root, 'backend', '.venv', 'Scripts', 'python.exe');
    const unixPython = path.join(root, 'backend', '.venv', 'bin', 'python');
    executable = process.env.MINA_PYTHON || (fs.existsSync(windowsPython) ? windowsPython : unixPython);
    args = ['run_sidecar.py'];
    cwd = path.join(root, 'backend');
  }
  if (!fs.existsSync(executable)) throw new Error(`The packaged runtime executable is missing: ${executable}`);
  // A restart keeps the earlier output: it shows why the runtime was replaced.
  (restarted ? fs.appendFileSync : fs.writeFileSync)(runtimeLogPath, `[${new Date().toISOString()}] Starting ${executable}\nWorking directory: ${cwd}\nPort: ${port || 'assigned by operating system'}\n`, 'utf8');
  const child = runtimeProcess = spawn(executable, args, { cwd, env: environment, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  // Nothing is written to the lifeline; a broken pipe only means the runtime exited.
  runtimeProcess.stdin?.on('error', () => {});
  const record = (stream, value) => {
    const line = `[${new Date().toISOString()}] [${stream}] ${value}`;
    appendBoundedLog(fs, runtimeLogPath, line);
    if (stream === 'stdout') process.stdout.write(`[runtime] ${value}`);
    else process.stderr.write(`[runtime] ${value}`);
  };
  runtimeProcess.stdout?.on('data', (value) => record('stdout', value));
  runtimeProcess.stderr?.on('data', (value) => record('stderr', value));
  runtimeProcess.on('error', (error) => {
    if (child === runtimeProcess) runtimeStartupError = error;
    try {
      fs.appendFileSync(runtimeLogPath, `[${new Date().toISOString()}] [spawn-error] ${error.stack || error}\n`);
    } catch { /* A failed log write must not crash the main process. */ }
  });
  runtimeProcess.on('exit', (code) => {
    try {
      fs.appendFileSync(runtimeLogPath, `[${new Date().toISOString()}] [exit] Runtime exited with code ${code}\n`);
    } catch { /* A failed log write must not stop the exit handling below. */ }
    // The guard ignores this while it replaces the runtime itself.
    if (child === runtimeProcess && runtimeReady && !app.isQuitting) void healthGuard?.crashed();
  });
  return executable;
}

// Checks the runtime while Studio is open and replaces it when it freezes or
// crashes. The port stays the same, so the Studio page and its unsaved work
// remain. The token is new and is sent only after the new process has bound the
// port exclusively, so nobody else on a shared host can receive a valid one.
let healthGuard;
let runtimeToken = null;
const recoveryLog = (message, details = '') => appendBoundedLog(fs, path.join(app.getPath('userData'), 'logs', 'runtime-recovery.log'),
  `[${new Date().toISOString()}] ${message}\n${details}`, 1024 * 1024);
const sendToStudio = (channel, value) => {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send(channel, value);
};
const probeRuntime = (port) => new Promise((resolve) => {
  const request = http.get(`http://127.0.0.1:${port}/api/runtime-guard`, { headers: runtimeToken ? { [header]: runtimeToken } : {} }, (response) => {
    response.resume();
    response.once('end', () => resolve(response.statusCode === 200));
    response.once('error', () => resolve(false));
  });
  // A deadline for the whole answer; request.setTimeout covers idle time only.
  const deadline = setTimeout(() => request.destroy(new Error('Runtime check timed out')), 5000);
  request.once('close', () => { clearTimeout(deadline); resolve(false); });
  request.on('error', () => resolve(false));
});
async function replaceRuntime(port, reason) {
  recoveryLog(`Runtime output before the restart (${reason}):`, `${logTail(runtimeLogPath, 60000)}\n`);
  const previous = runtimeProcess;
  const packagedToken = runtimeToken !== null;
  runtimeToken = packagedToken ? '' : null;
  await stopRuntime(previous, 7000);
  if (previous && previous.exitCode === null && previous.signalCode === null) {
    await new Promise((resolve) => { previous.once('exit', resolve); setTimeout(resolve, 3000); });
  }
  if (app.isQuitting) throw new Error('Studio is closing.');
  const token = packagedToken ? crypto.randomBytes(32).toString('hex') : null;
  const executable = startRuntime(port, token, true);
  if (token) await waitForPort(runtimeProcess, startup.signal, 60000);
  runtimeToken = token;
  await healthReady(port, executable, startup.signal, token);
}
function guardRuntime(port) {
  healthGuard = createHealthGuard({
    probe: () => probeRuntime(port),
    restart: (reason) => replaceRuntime(port, reason),
    record: recoveryLog,
    onChange: (status) => sendToStudio('mina:runtime-recovery', status),
  });
  healthGuard.start();
}
const mayReloadStudio = createReloadLimit();
let studioReloadedAt = 0;
ipcMain.handle('mina:get-runtime-recovery', (event) => {
  requireTrusted(event, 'runtime recovery request');
  const status = healthGuard?.status() ?? { state: 'ready', reason: '', at: 0, restarts: 0 };
  return studioReloadedAt > status.at ? { state: 'recovered', reason: 'studio', at: studioReloadedAt, restarts: 0 } : status;
});
ipcMain.handle('mina:restart-runtime', (event) => {
  requireTrusted(event, 'runtime restart request');
  return healthGuard ? healthGuard.restartNow() : false;
});

async function createWindow() {
  const token = app.isPackaged ? crypto.randomBytes(32).toString('hex') : null;
  if (startup.signal.aborted) return;
  // Start the sidecar before constructing the window, which can take time
  // on a busy machine. Only the Studio navigation waits for its health check.
  runtimeToken = token;
  const executable = startRuntime(token ? 0 : 8787, token);
  const portReady = token ? waitForPort(runtimeProcess, startup.signal, 120000) : Promise.resolve(8787);
  recordStartup('Runtime process started');
  publishStartup(1);
  mainWindow = new BrowserWindow({
    width: 1600,
    height: 1000,
    minWidth: 1100,
    minHeight: 720,
    backgroundColor: '#071522',
    title: 'MINA Studio',
    // Window and taskbar icon: multi-size .ico on Windows, PNG elsewhere (macOS uses the .app bundle icon).
    icon: path.join(__dirname, process.platform === 'win32' ? 'mina-icon.ico' : 'mina-icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  guardPermissions(mainWindow.webContents.session, allowedOrigins);
  let splashLoadedAt;
  const splash = mainWindow.loadFile(path.join(__dirname, 'startup.html')).then(() => {
    splashLoadedAt = performance.now();
  }, () => {});
  if (process.platform === 'darwin') {
    // macOS has no window menu: without an application menu, Cmd+C/V/X/A/Z,
    // Cmd+Q and Cmd+H do nothing.
    Menu.setApplicationMenu(Menu.buildFromTemplate([{ role: 'appMenu' }, { role: 'editMenu' }, { role: 'windowMenu' }]));
  } else {
    mainWindow.removeMenu();
  }
  mainWindow.webContents.on('will-prevent-unload', (event) => {
    // Electron normally honors a renderer's unload veto. Once the workspace
    // has resolved unsaved projects, let the approved native close finish.
    if (windowCloseApproved) event.preventDefault();
  });
  mainWindow.on('close', (event) => {
    // BrowserWindow's native close button bypasses the renderer's project
    // close modal. Ask the renderer to resolve unsaved work first; it invokes
    // mina:complete-window-close only after Save or Discard.
    if (!rendererReady || windowCloseApproved || app.isQuitting) return;
    event.preventDefault();
    requestRendererClose();
  });
  // A crashed or hung renderer can no longer answer the close request, so
  // the native close must not be intercepted until it recovers.
  mainWindow.webContents.on('render-process-gone', () => {
    rendererReady = false;
    studioPageLoaded = false;
  });
  mainWindow.webContents.on('unresponsive', () => { rendererReady = false; });
  mainWindow.webContents.on('responsive', () => { rendererReady = studioPageLoaded; });
  mainWindow.webContents.on('did-start-navigation', (event, _url, isInPlace, isMainFrame) => {
    // Newer Electron versions describe the navigation on the event object.
    const mainFrame = event?.isMainFrame ?? isMainFrame;
    const sameDocument = event?.isSameDocument ?? isInPlace;
    if (mainFrame && !sameDocument) rendererReady = false;
  });
  mainWindow.webContents.on('did-finish-load', () => {
    const origin = (() => { try { return new URL(mainWindow.webContents.getURL()).origin; } catch { return ''; } })();
    studioPageLoaded = appOrigins.has(origin);
    rendererReady = studioPageLoaded;
  });
  guardNavigation(mainWindow.webContents, allowedOrigins, openExternal);
  let runtimePort;
  try {
    runtimePort = await portReady;
  } catch (error) {
    throw new Error(`${error.message}\nStartup log: ${runtimeLogPath}\n${logTail(runtimeLogPath)}`);
  }
  const origin = `http://127.0.0.1:${runtimePort}`;
  const studioUrl = token ? origin : process.env.MINA_DEV_URL || origin;
  appOrigins.add(origin);
  try { appOrigins.add(new URL(studioUrl).origin); } catch { /* loadURL reports an invalid development URL. */ }
  if (token) protectStudioRequests(mainWindow.webContents, origin, () => runtimeToken);
  await healthReady(runtimePort, executable, startup.signal, token);
  if (mainWindow.isDestroyed()) return;
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    if (app.isQuitting || !['crashed', 'oom', 'abnormal-exit', 'launch-failed', 'integrity-failure'].includes(details.reason)) return;
    const body = JSON.stringify('studio.renderer_crash');
    const request = http.request(`${origin}/api/studio-diagnostics/events`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body), ...(runtimeToken ? { [header]: runtimeToken } : {}) },
    }, response => response.resume());
    request.setTimeout(1000, () => request.destroy());
    request.on('error', () => {});
    request.end(body);
    // Bring Studio back instead of leaving an empty window.
    if (!mayReloadStudio()) {
      recoveryLog(`The Studio page crashed again (${details.reason}); it was not reloaded.`);
      dialog.showErrorBox('MINA Studio', 'The Studio page keeps crashing. Close and reopen MINA Studio.');
      return;
    }
    recoveryLog(`The Studio page crashed (${details.reason}) and was reloaded.`);
    studioReloadedAt = Date.now();
    setImmediate(() => { if (!mainWindow.isDestroyed()) mainWindow.loadURL(studioUrl).catch(() => {}); });
  });
  runtimeReady = true;
  guardRuntime(runtimePort);
  recordStartup('Runtime ready');
  publishStartup(2);
  // This navigation may replace an unfinished splash on a fast launch.
  await mainWindow.loadURL(studioUrl);
  if (mainWindow.isDestroyed()) return;
  studioPageLoaded = true;
  rendererReady = true;
  await splash;
  if (splashLoadedAt !== undefined) recordStartup('Startup page loaded', splashLoadedAt);
  recordStartup('Studio page loaded');
  if (!startupStatus.failed) publishStartup(3);
}

registerExportSave(ipcMain, dialog, () => mainWindow, fileAccess);

ipcMain.handle('mina:select-archive-output', async (event, options = {}) => {
  requireTrusted(event, 'archive output request');
  const result = await dialog.showSaveDialog(mainWindow, {
    title: String(options.title || 'Choose archive output file').slice(0, 120),
    defaultPath: path.basename(String(options.filename || 'application.ear')),
    filters: Array.isArray(options.filters) ? options.filters : [{ name: 'MINA archive', extensions: ['ear', 'mpkg', 'zip', 'tar.gz'] }],
  });
  if (result.canceled || !result.filePath) return null;
  return fileAccess.approve(result.filePath);
});

const safeProjectPart = (value, fallback = 'item') => {
  const normalized = String(value || '').replace(/[^A-Za-z0-9_.-]+/g, '-').replace(/^-+|-+$/g, '');
  return normalized || fallback;
};
const diskPackagePath = (value = 'Default') => {
  if (typeof value !== 'string' || !/^[\p{L}\p{N}_-]+(?:\/[\p{L}\p{N}_-]+){0,15}$/u.test(value)) {
    throw new Error('Invalid project package path.');
  }
  if (value.split('/').some(part => /^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$/i.test(part))) {
    throw new Error('A package name is reserved by Windows.');
  }
  return value;
};
const writeProjectJson = (filePath, value) => {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const temporary = `${filePath}.tmp`;
  fs.writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  fs.renameSync(temporary, filePath);
};

/** resources/<folder>/<name> of a file under Resources; a name may contain two dots, but not be "..". */
const projectFilePath = (value) => {
  const parts = typeof value === 'string' ? value.split('/') : [];
  if (parts[0] !== 'resources' || parts.length < 3 || parts.some(part => !part || part === '.' || part === '..' || /[\\:*?"<>|\u0000-\u001f]/.test(part))) {
    throw new Error('Invalid file path in project.json.');
  }
  return parts.join(path.sep);
};

const readProjectFolder = (folderPath) => {
  const descriptorPath = path.join(folderPath, 'project.json');
  if (!fs.existsSync(descriptorPath)) throw new Error('The selected folder does not contain project.json.');
  const metadata = JSON.parse(fs.readFileSync(descriptorPath, 'utf8'));
  const layout = metadata.layout && typeof metadata.layout === 'object' ? metadata.layout : {};
  // Accept folders produced by older Studio builds, which kept the complete
  // project directly in project.json instead of using a layout manifest.
  if (!metadata.layout && Array.isArray(metadata.tasks)) {
    return { path: folderPath, name: path.basename(folderPath), project: metadata, kind: 'folder' };
  }
  const relativePath = (value, label) => {
    if (typeof value !== 'string' || !value.trim() || path.isAbsolute(value) || value.includes('..')) throw new Error(`Invalid ${label} path in project.json.`);
    return value.replaceAll('/', path.sep);
  };
  const readJson = (relative, label) => {
    const target = path.join(folderPath, relativePath(relative, label));
    if (!fs.existsSync(target) || !fs.statSync(target).isFile()) throw new Error(`Missing ${label}: ${relative}`);
    return JSON.parse(fs.readFileSync(target, 'utf8'));
  };
  const taskFiles = Array.isArray(layout.tasks) ? layout.tasks : [];
  const resourceFiles = Array.isArray(layout.resources) ? layout.resources : [];
  const schemaFiles = Array.isArray(layout.schemas) ? layout.schemas : [];
  const propertyFiles = Array.isArray(layout.properties) ? layout.properties : [];
  const properties = Object.fromEntries(propertyFiles.map((relative) => {
    const value = readJson(relative, 'environment properties');
    if (!value.environment) throw new Error(`Environment properties file ${relative} has no environment name.`);
    return [value.environment, value.values && typeof value.values === 'object' ? value.values : {}];
  }));
  const schemas = schemaFiles.map((relative) => {
    const normalized = relativePath(relative, 'schema');
    const target = path.join(folderPath, normalized);
    if (!fs.existsSync(target) || !fs.statSync(target).isFile()) throw new Error(`Missing schema: ${relative}`);
    const metaPath = `${target}.meta.json`;
    const meta = fs.existsSync(metaPath) ? JSON.parse(fs.readFileSync(metaPath, 'utf8')) : {
      source_path: normalized.split(path.sep).join('/').replace(/^schemas\//i, ''),
    };
    return { id: meta.id || safeProjectPart(path.basename(normalized, path.extname(normalized))), name: meta.name || path.basename(normalized),
      content: fs.readFileSync(target, 'utf8'), source_path: meta.source_path || '', package_path: meta.package_path || 'Default',
      ...(meta.sample === true ? { sample: true } : {}) };
  });
  const tests = (Array.isArray(layout.tests) ? layout.tests : []).map(item => readJson(item, 'test suite')).filter(item => item.name && item.suite);
  // Files of any type: resources/<folder>/<name>.
  const files = (Array.isArray(layout.files) ? layout.files : []).map((relative) => {
    const target = path.join(folderPath, projectFilePath(relative));
    if (!fs.existsSync(target) || !fs.statSync(target).isFile()) throw new Error(`Missing file: ${relative}`);
    const parts = relative.split('/');
    return { folder: parts.slice(1, -1).join('/'), name: parts.at(-1), content: fs.readFileSync(target).toString('base64') };
  });
  const packaging = layout.packaging ? readJson(layout.packaging, 'packaging') : {};
  const tasks = taskFiles.map((item) => readJson(item, 'task'));
  tasks.forEach((task) => (task.activities || []).forEach((activity) => {
    const artifact = activity.config && activity.config.projectArtifact;
    if (artifact) activity.config.artifactPath = path.join(folderPath, relativePath(artifact, 'project artifact'));
  }));
  const project = { ...metadata, layout: undefined, tasks, resources: resourceFiles.map((item) => readJson(item, 'resource')), schemas, properties, packaging };
  delete project.layout;
  if (files.length) project.files = files;
  if (tests.length) project.test_suites = Object.fromEntries(tests.map(item => [String(item.name), item.suite]));
  return { path: folderPath, name: path.basename(folderPath), project, kind: 'folder' };
};

const isInsidePath = (root, candidate) => {
  const relative = path.relative(path.resolve(root), path.resolve(candidate));
  return relative === '' || (!!relative && !relative.startsWith('..') && !path.isAbsolute(relative));
};
const realPathOrSelf = (value) => {
  try { return fs.realpathSync.native(value); } catch { return path.resolve(value); }
};

// Writes a project folder. Code artifacts are copied only from a location the
// user selected in this session: the destination folder itself, a project
// folder opened or saved through a native dialog, or a code artifact picked
// with the artifact browser. Other paths are left untouched and reported.
const writeProjectFolderContents = (folderPath, options = {}, isAllowedArtifact = () => false) => {
  const skippedArtifacts = [];
  const project = options.project || {};
  const tasks = structuredClone(Array.isArray(project.tasks) ? project.tasks : []);
  const resources = Array.isArray(project.resources) ? project.resources : [];
  const schemas = Array.isArray(project.schemas) ? project.schemas : [];
  const properties = project.properties || {};
  const packageRoots = { tasks: 'tasks', resources: 'resources/connections', schemas: 'schemas' };
  const taskFiles = tasks.map(item => `tasks/${diskPackagePath(item.package_path)}/${safeProjectPart(item.id)}.json`);
  const resourceFiles = resources.map(item => `resources/connections/${diskPackagePath(item.package_path)}/${safeProjectPart(item.id)}.json`);
  const schemaFiles = schemas.map(item => `schemas/${diskPackagePath(item.package_path)}/${safeProjectPart(item.name || item.id, 'schema.xsd')}`);
  const propertyFiles = Object.keys(properties).map((environment) => `properties/${safeProjectPart(environment)}.json`);
  const testFiles = [];
  for (const name of Object.keys(project.test_suites || {})) {
    const base = name.replace(/[^\p{L}\p{N}_-]+/gu, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'suite';
    let file = `tests/${base}.test.json`;
    for (let index = 2; testFiles.some(item => item.toLowerCase() === file.toLowerCase()); index++) file = `tests/${base}-${index}.test.json`;
    testFiles.push(file);
  }
  const files = Array.isArray(project.files) ? project.files : [];
  const filePaths = files.map(item => `resources/${item.folder}/${item.name}`);
  const savedPaths = [...filePaths, ...taskFiles, ...resourceFiles, ...propertyFiles, ...schemaFiles, ...schemaFiles.map(relative => `${relative}.meta.json`)].map(relative => relative.toLowerCase());
  if (new Set(savedPaths).size !== savedPaths.length) throw new Error('Two project objects resolve to the same folder file name.');
  for (const [category, root] of Object.entries(packageRoots)) {
    for (const packagePath of project.object_packages?.[category] || []) {
      fs.mkdirSync(path.join(folderPath, root, diskPackagePath(packagePath)), { recursive: true });
    }
  }
  const artifacts = new Map();
  const occupied = new Set();
  // Reserve previously imported artifacts before allocating names for new
  // ones, even when their activities were reordered in the designer.
  const codeFolder = path.resolve(folderPath, 'resources/code');
  for (const task of tasks) for (const activity of task.activities || []) {
    const source = activity.config?.artifactPath;
    if (source && path.dirname(path.resolve(source)) === codeFolder) {
      const name = path.basename(source);
      artifacts.set(path.resolve(source), name);
      occupied.add(name.toLowerCase());
    }
  }
  tasks.forEach((task) => (task.activities || []).forEach((activity) => {
    const source = activity.config?.artifactPath;
    if (!source || typeof source !== 'string' || !fs.existsSync(source) || !fs.statSync(source).isFile()) return;
    const realSource = realPathOrSelf(source);
    // Real paths are compared so a link inside the folder cannot point elsewhere.
    const inDestination = isInsidePath(realPathOrSelf(folderPath), realSource);
    if (!inDestination && !isAllowedArtifact(realSource)) {
      skippedArtifacts.push(path.basename(source));
      return;
    }
    const identity = path.resolve(source);
    let name = artifacts.get(identity);
    if (!name) {
      const base = safeProjectPart(path.basename(source));
      const extension = path.extname(base);
      const stem = base.slice(0, base.length - extension.length);
      name = base;
      for (let i = 2; occupied.has(name.toLowerCase()); i++) name = `${stem}-${i}${extension}`;
      occupied.add(name.toLowerCase());
      artifacts.set(identity, name);
    }
    const relative = `resources/code/${name}`;
    const target = path.join(folderPath, relative);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    if (path.resolve(source) !== path.resolve(target)) fs.copyFileSync(source, target);
    activity.config.artifactPath = target;
    activity.config.projectArtifact = relative.replaceAll('\\', '/');
  }));
  const metadata = { ...project, tasks: undefined, resources: undefined, schemas: undefined, properties: undefined, packaging: undefined, process: undefined, test_suites: undefined, files: undefined,
    layout: { format: 'mina-folder-project', version: 1, tasks: taskFiles, resources: resourceFiles, schemas: schemaFiles, properties: propertyFiles, tests: testFiles, files: filePaths, packaging: 'packaging/packaging.json' } };
  // Every project has a Tests folder, also before its first suite.
  fs.mkdirSync(path.join(folderPath, 'tests'), { recursive: true });
  // And a Files folder. Folders without files are kept too.
  for (const folder of ['Files', ...(project.file_folders || []), ...files.map(item => item.folder)]) {
    fs.mkdirSync(path.dirname(path.join(folderPath, projectFilePath(`resources/${folder}/file`))), { recursive: true });
  }
  files.forEach((item, index) => fs.writeFileSync(path.join(folderPath, projectFilePath(filePaths[index])), Buffer.from(item.content || '', 'base64')));
  Object.entries(project.test_suites || {}).forEach(([name, suite], index) => writeProjectJson(path.join(folderPath, testFiles[index]), { name, suite }));
  tasks.forEach((item, index) => writeProjectJson(path.join(folderPath, taskFiles[index]), item));
  resources.forEach((item, index) => writeProjectJson(path.join(folderPath, resourceFiles[index]), item));
  schemas.forEach((item, index) => {
    const target = path.join(folderPath, schemaFiles[index]);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, item.content || '', 'utf8');
    const { id, name, source_path, package_path, sample } = item;
    writeProjectJson(`${target}.meta.json`, { id, name, source_path, package_path, ...(sample === true ? { sample: true } : {}) });
  });
  Object.entries(properties).forEach(([environment, values], index) => writeProjectJson(path.join(folderPath, propertyFiles[index]), { environment, values }));
  writeProjectJson(path.join(folderPath, 'packaging', 'packaging.json'), project.packaging || {});
  writeProjectJson(path.join(folderPath, 'project.json'), metadata);
  return { folderPath, skippedArtifacts };
};

ipcMain.handle('mina:save-project-folder', async (event, options = {}) => {
  requireTrusted(event, 'project folder save request');
  const requested = typeof options.path === 'string' && options.path.trim() ? options.path : '';
  let folderPath = requested && fileAccess.isApproved(requested) ? requested : '';
  if (!folderPath) {
    const result = await dialog.showOpenDialog(mainWindow, {
      title: 'Choose where to save the MINA project folder',
      buttonLabel: 'Select folder',
      properties: ['openDirectory', 'createDirectory'],
      ...(requested ? { defaultPath: requested } : {}),
    });
    if (result.canceled || !result.filePaths[0]) return null;
    const parent = result.filePaths[0];
    const folderName = safeProjectPart(options.folderName, 'MINAProject');
    folderPath = path.basename(parent).toLowerCase() === folderName.toLowerCase() ? parent : path.join(parent, folderName);
  }
  const allowedRoots = [...projectFolders, ...(app.isReady() ? [path.join(app.getPath('userData'), 'workspace-data')] : [])];
  const isAllowedArtifact = (candidate) => codeArtifacts.has(pathKey(candidate)) ||
    allowedRoots.some((root) => isInsidePath(root, candidate) || isInsidePath(realPathOrSelf(root), candidate));
  // Never write into a project folder another user has open.
  fs.mkdirSync(folderPath, { recursive: true });
  const { alreadyHeld } = projectLocks.acquire(folderPath, 'folder');
  let skippedArtifacts;
  try {
    ({ skippedArtifacts } = writeProjectFolderContents(folderPath, options, isAllowedArtifact));
  } finally {
    // Export writes a copy: lock only while writing. Save keeps the lock while the project is open.
    if (options.keepLock === false && !alreadyHeld) projectLocks.release(folderPath);
  }
  if (skippedArtifacts.length) {
    console.warn(`[mina] Not copied into ${folderPath}; reselect these code artifacts in Studio: ${skippedArtifacts.join(', ')}`);
  }
  approveProjectFolder(folderPath);
  return folderPath;
});

ipcMain.handle('mina:open-file', async (event, fileType) => {
  requireTrusted(event, 'project open request');
  const extensions = fileType === 'mpackage' ? ['mpackage']
    : fileType === 'mpkg' ? ['mpkg']
    : fileType === 'legacy' ? ['ifproject', 'ifpackage']
    : fileType === 'ifproject' ? ['ifproject']
    : fileType === 'ifpackage' ? ['ifpackage']
    : fileType === 'zip' ? ['zip']
    : fileType === 'bwp' ? ['bwp']
    : fileType === 'json' ? ['json']
    : ['mpackage', 'mpkg', 'ifproject', 'ifpackage', 'zip', 'json', 'bwp'];
  const result = await dialog.showOpenDialog(mainWindow, {
    // Import must be a file picker. Combining openFile and openDirectory on
    // Windows causes Electron to show a folder-only dialog and prevents the
    // project-package filters from being selected.
    properties: ['openFile'],
    filters: [{ name: 'MINA Project', extensions }],
  });
  if (result.canceled || !result.filePaths[0]) return null;
  return openProjectFileResult(result.filePaths[0]);
});

ipcMain.handle('mina:open-utility-file', async (event, options = {}) => {
  requireTrusted(event, 'file open request');
  const extensions = Array.isArray(options.extensions) ? options.extensions.map((value) => String(value).replace(/^\./, '')).filter((value) => /^[A-Za-z0-9]+$/.test(value)).slice(0, 20) : [];
  const result = await dialog.showOpenDialog(mainWindow, {
    title: String(options.title || 'Open file').slice(0, 120),
    properties: ['openFile'],
    filters: extensions.length ? [{ name: String(options.filterName || 'Supported files').slice(0, 80), extensions }, { name: 'All files', extensions: ['*'] }] : [{ name: 'All files', extensions: ['*'] }],
  });
  if (result.canceled || !result.filePaths[0]) return null;
  const filePath = result.filePaths[0], stats = fs.statSync(filePath), id = crypto.randomUUID();
  utilityFiles.set(id, filePath);
  return { id, name: path.basename(filePath), size: stats.size, modified: stats.mtimeMs };
});

ipcMain.handle('mina:read-utility-file-chunk', async (event, options = {}) => {
  requireTrusted(event, 'file read request');
  const filePath = utilityFiles.get(String(options.id || ''));
  if (!filePath) throw new Error('The file handle is closed or was not selected by this Studio session.');
  const stats = await fs.promises.stat(filePath), offset = Math.floor(Math.max(0, Math.min(Number(options.offset) || 0, stats.size)));
  const length = Math.floor(Math.max(1, Math.min(Number(options.length) || 1048576, 4 * 1024 * 1024, stats.size - offset)));
  if (!length) return { offset, length: 0, size: stats.size, base64: '', eof: true };
  const handle = await fs.promises.open(filePath, 'r');
  try {
    const buffer = Buffer.allocUnsafe(length), result = await handle.read(buffer, 0, length, offset), bytes = buffer.subarray(0, result.bytesRead);
    return { offset, length: result.bytesRead, size: stats.size, base64: bytes.toString('base64'), eof: offset + result.bytesRead >= stats.size };
  } finally { await handle.close(); }
});

ipcMain.handle('mina:save-utility-file-window', async (event, options = {}) => {
  requireTrusted(event, 'file save request');
  const filePath = utilityFiles.get(String(options.id || ''));
  if (!filePath) throw new Error('The file handle is closed or was not selected by this Studio session.');
  const stats = await fs.promises.stat(filePath), expectedModified = Number(options.expectedModified);
  if (Number.isFinite(expectedModified) && Math.abs(stats.mtimeMs - expectedModified) > 1) throw new Error('The file changed outside Studio. Reopen it before saving to avoid overwriting newer content.');
  const offset = Math.floor(Math.max(0, Math.min(Number(options.offset) || 0, stats.size)));
  const originalLength = Math.floor(Math.max(0, Math.min(Number(options.originalLength) || 0, stats.size - offset)));
  const replacement = Buffer.from(String(options.base64 || ''), 'base64');
  if (replacement.length > 64 * 1024 * 1024) throw new Error('The edited window exceeds the 64 MB safe-save limit. Save smaller windows instead.');
  const temporaryPath = path.join(path.dirname(filePath), `.${path.basename(filePath)}.${crypto.randomUUID()}.mina-tmp`);
  let source, target;
  try {
    source = await fs.promises.open(filePath, 'r');
    target = await fs.promises.open(temporaryPath, 'wx', stats.mode);
    const copyRange = async (start, end) => {
      const buffer = Buffer.allocUnsafe(1024 * 1024);
      let position = start;
      while (position < end) {
        const requested = Math.min(buffer.length, end - position), result = await source.read(buffer, 0, requested, position);
        if (!result.bytesRead) break;
        await target.write(buffer, 0, result.bytesRead, null);
        position += result.bytesRead;
      }
    };
    await copyRange(0, offset);
    if (replacement.length) await target.write(replacement, 0, replacement.length, null);
    await copyRange(offset + originalLength, stats.size);
    await target.sync();
    await source.close(); source = null;
    await target.close(); target = null;
    await fs.promises.rename(temporaryPath, filePath);
    const updated = await fs.promises.stat(filePath);
    return { name: path.basename(filePath), size: updated.size, modified: updated.mtimeMs };
  } catch (error) {
    if (source) await source.close().catch(() => undefined);
    if (target) await target.close().catch(() => undefined);
    await fs.promises.unlink(temporaryPath).catch(() => undefined);
    throw error;
  }
});

ipcMain.handle('mina:save-utility-file-as', async (event, options = {}) => {
  requireTrusted(event, 'file save request');
  const extensions = Array.isArray(options.extensions) ? options.extensions.map((value) => String(value).replace(/^\./, '')).filter((value) => /^[A-Za-z0-9]+$/.test(value)).slice(0, 20) : [];
  const result = await dialog.showSaveDialog(mainWindow, {
    title: String(options.title || 'Save file as').slice(0, 120),
    defaultPath: path.basename(String(options.filename || 'untitled.txt')),
    filters: extensions.length ? [{ name: String(options.filterName || 'Supported files').slice(0, 80), extensions }, { name: 'All files', extensions: ['*'] }] : [{ name: 'All files', extensions: ['*'] }],
  });
  if (result.canceled || !result.filePath) return null;
  const replacement = Buffer.from(String(options.base64 || ''), 'base64');
  if (replacement.length > 64 * 1024 * 1024) throw new Error('The editor content exceeds the 64 MB safe-save limit. Save smaller windows instead.');
  const filePath = result.filePath, temporaryPath = path.join(path.dirname(filePath), `.${path.basename(filePath)}.${crypto.randomUUID()}.mina-tmp`);
  try {
    await fs.promises.writeFile(temporaryPath, replacement, { flag: 'wx' });
    await fs.promises.rename(temporaryPath, filePath);
  } catch (error) {
    await fs.promises.unlink(temporaryPath).catch(() => undefined);
    throw error;
  }
  const stats = await fs.promises.stat(filePath), id = crypto.randomUUID();
  utilityFiles.set(id, filePath);
  return { id, name: path.basename(filePath), size: stats.size, modified: stats.mtimeMs };
});

ipcMain.handle('mina:close-utility-file', (event, id) => {
  requireTrusted(event, 'file close request');
  return utilityFiles.delete(String(id || ''));
});
ipcMain.handle('mina:exit', (event) => {
  requireTrusted(event, 'exit request');
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.close();
  return true;
});
ipcMain.handle('mina:complete-window-close', (event) => {
  if (!mainWindow || mainWindow.isDestroyed()) return true;
  requireTrusted(event, 'window close request');
  clearTimeout(closeRequestTimer);
  closeRequestTimer = undefined;
  windowCloseApproved = true;
  mainWindow.close();
  return true;
});

// Project files travel to the renderer as a Buffer (a Uint8Array after
// structured cloning) instead of a JavaScript number array, which needed
// several bytes of heap per file byte.
async function openProjectFileResult(filePath) {
  const { alreadyHeld } = projectLocks.acquire(filePath, 'file');
  try {
    const bytes = await fs.promises.readFile(filePath);
    fileAccess.approve(filePath);
    return { path: filePath, name: path.basename(filePath), bytes, kind: 'file' };
  } catch (error) {
    if (!alreadyHeld) projectLocks.release(filePath);
    throw error;
  }
}
const openProjectFolderResult = (folderPath) => {
  const { alreadyHeld } = projectLocks.acquire(folderPath, 'folder');
  try {
    const opened = readProjectFolder(folderPath);
    approveProjectFolder(folderPath);
    return opened;
  } catch (error) {
    if (!alreadyHeld) projectLocks.release(folderPath);
    throw error;
  }
};

// The renderer locks a remembered location when it reopens a saved project, and
// releases a location when its project tab closes.
ipcMain.handle('mina:lock-project-location', (event, options = {}) => {
  requireTrusted(event, 'project lock request');
  const target = typeof options.path === 'string' ? options.path : '';
  if (!target || !path.isAbsolute(target) || !fs.existsSync(target)) return { locked: false };
  const kind = options.kind === 'file' ? 'file' : 'folder';
  if (kind === 'folder' && !fs.existsSync(path.join(target, 'project.json'))) return { locked: false };
  if (kind === 'file' && !fs.statSync(target).isFile()) return { locked: false };
  // Locking does not approve the path for writing: Save still confirms a
  // remembered location with a dialog, as before.
  projectLocks.acquire(target, kind);
  return { locked: true };
});
ipcMain.handle('mina:release-project-location', (event, target) => {
  requireTrusted(event, 'project lock release');
  return projectLocks.release(typeof target === 'string' ? target : '');
});

ipcMain.handle('mina:open-project-folder', async (event) => {
  requireTrusted(event, 'project folder open request');
  const result = await dialog.showOpenDialog(mainWindow, { title: 'Open MINA project folder', buttonLabel: 'Open folder', properties: ['openDirectory'] });
  if (result.canceled || !result.filePaths[0]) return null;
  return openProjectFolderResult(result.filePaths[0]);
});

ipcMain.handle('mina:open-project-source', async (event) => {
  requireTrusted(event, 'project open request');
  const choice = await dialog.showMessageBox(mainWindow, {
    type: 'question',
    title: 'Open MINA project',
    message: 'Choose the project source to open',
    buttons: ['Project file', 'Project folder', 'Cancel'],
    defaultId: 0,
    cancelId: 2,
  });
  if (choice.response === 2) return null;
  if (choice.response === 1) {
    const result = await dialog.showOpenDialog(mainWindow, { title: 'Open MINA project folder', buttonLabel: 'Open folder', properties: ['openDirectory'] });
    if (result.canceled || !result.filePaths[0]) return null;
    return openProjectFolderResult(result.filePaths[0]);
  }
  const result = await dialog.showOpenDialog(mainWindow, { title: 'Open MINA project file', properties: ['openFile'], filters: [{ name: 'MINA Project', extensions: ['mpackage', 'mpkg', 'ifproject', 'ifpackage', 'zip', 'json', 'bwp'] }] });
  if (result.canceled || !result.filePaths[0]) return null;
  return openProjectFileResult(result.filePaths[0]);
});

ipcMain.handle('mina:select-code-artifact', async (event, kind) => {
  requireTrusted(event, 'code artifact request');
  const filters = kind === 'python'
    ? [{ name: 'Python module or package', extensions: ['py', 'zip', 'whl'] }]
    : [{ name: 'Java class or library', extensions: ['jar', 'class', 'java'] }];
  const result = await dialog.showOpenDialog(mainWindow, { properties: ['openFile'], filters });
  if (result.canceled || !result.filePaths[0]) return null;
  const filePath = result.filePaths[0];
  codeArtifacts.add(pathKey(filePath));
  codeArtifacts.add(pathKey(realPathOrSelf(filePath)));
  return { path: filePath, name: path.basename(filePath), kind: kind === 'python' ? 'python' : 'java' };
});

if (app.isPackaged && !app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  });
  app.whenReady().then(createWindow).catch((error) => {
    if (!startup.signal.aborted) {
      publishStartup(startupStatus.step, true, 'Studio startup failed');
      dialog.showErrorBox('MINA Studio', error.stack || String(error));
    }
    app.quit();
  });
}
app.on('window-all-closed', () => app.quit());
app.on('before-quit', (event) => {
  if (rendererReady && !windowCloseApproved && mainWindow && !mainWindow.isDestroyed()) {
    event.preventDefault();
    requestRendererClose();
    return;
  }
  app.isQuitting = true;
  healthGuard?.stop();
  startup.abort();
});
// Let the runtime shut down cleanly (it closes listeners, JVM bridges and SAP
// sessions) before the app exits; stopRuntime kills it if it does not exit.
let runtimeStopped = false;
let runtimeStopping = false;
app.on('will-quit', (event) => {
  projectLocks.releaseAll();
  if (runtimeStopped || !runtimeProcess || runtimeProcess.exitCode !== null || runtimeProcess.signalCode !== null) return;
  event.preventDefault();
  if (runtimeStopping) return;
  runtimeStopping = true;
  stopRuntime(runtimeProcess, 8000).finally(() => {
    runtimeStopped = true;
    app.quit();
  });
});
