const { app, BrowserWindow, dialog, ipcMain } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const crypto = require('node:crypto');
const { performance } = require('node:perf_hooks');
const { header, waitForPort, protectStudioRequests } = require('./desktop-access.cjs');
const { registerExportSave } = require('./save-export.cjs');

const desktopStarted = performance.now();
let mainWindow;
let rendererReady = false;
let runtimeReady = false;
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
  if (!mainWindow || event.sender !== mainWindow.webContents || event.senderFrame !== mainWindow.webContents.mainFrame)
    throw new Error('Untrusted startup status request');
  return startupStatus;
});
ipcMain.handle('mina:app-info', (event) => {
  if (!mainWindow || event.sender !== mainWindow.webContents || event.senderFrame !== mainWindow.webContents.mainFrame) throw new Error('Untrusted application information request');
  return { version: app.getVersion(), platform: process.platform, packaged: app.isPackaged };
});
let runtimeProcess;
let runtimeStartupError;
let runtimeLogPath;
let windowCloseApproved = false;
const utilityFiles = new Map();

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
      details ? `\nLast runtime output:\n${details}` : '\nThe runtime produced no output. Check antivirus quarantine and Windows Event Viewer.',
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

function startRuntime(port, token) {
  runtimeStartupError = undefined;
  const logDirectory = path.join(app.getPath('userData'), 'logs');
  fs.mkdirSync(logDirectory, { recursive: true });
  runtimeLogPath = path.join(logDirectory, 'runtime-startup.log');
  const environment = {
    ...process.env,
    MINA_PORT: String(port),
    MINA_DATA_DIR: path.join(app.getPath('userData'), 'workspace-data'),
    MINA_LOG_LEVEL: process.env.MINA_LOG_LEVEL || 'warning',
    MINA_BUILD_VERSION: app.getVersion(),
    PYTHONUTF8: '1',
  };
  if (token) environment.MINA_DESKTOP_TOKEN = token;
  else delete environment.MINA_DESKTOP_TOKEN;
  let executable;
  let args = [];
  let cwd;
  if (app.isPackaged) {
    executable = path.join(process.resourcesPath, 'runtime', 'MINARuntime', process.platform === 'win32' ? 'MINARuntime.exe' : 'MINARuntime');
    cwd = path.dirname(executable);
  } else {
    const root = path.resolve(__dirname, '..', '..');
    const windowsPython = path.join(root, 'backend', '.venv', 'Scripts', 'python.exe');
    const unixPython = path.join(root, 'backend', '.venv', 'bin', 'python');
    executable = process.env.MINA_PYTHON || (fs.existsSync(windowsPython) ? windowsPython : unixPython);
    args = ['run_sidecar.py'];
    cwd = path.join(root, 'backend');
  }
  if (!fs.existsSync(executable)) throw new Error(`The packaged runtime executable is missing: ${executable}`);
  fs.writeFileSync(runtimeLogPath, `[${new Date().toISOString()}] Starting ${executable}\nWorking directory: ${cwd}\nPort: ${port || 'assigned by operating system'}\n`, 'utf8');
  runtimeProcess = spawn(executable, args, { cwd, env: environment, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  const record = (stream, value) => {
    const line = `[${new Date().toISOString()}] [${stream}] ${value}`;
    fs.appendFileSync(runtimeLogPath, line);
    if (stream === 'stdout') process.stdout.write(`[runtime] ${value}`);
    else process.stderr.write(`[runtime] ${value}`);
  };
  runtimeProcess.stdout?.on('data', (value) => record('stdout', value));
  runtimeProcess.stderr?.on('data', (value) => record('stderr', value));
  runtimeProcess.on('error', (error) => {
    runtimeStartupError = error;
    fs.appendFileSync(runtimeLogPath, `[${new Date().toISOString()}] [spawn-error] ${error.stack || error}\n`);
  });
  runtimeProcess.on('exit', (code) => {
    fs.appendFileSync(runtimeLogPath, `[${new Date().toISOString()}] [exit] Runtime exited with code ${code}\n`);
    if (runtimeReady && !app.isQuitting && mainWindow && !mainWindow.isDestroyed()) {
      publishStartup(startupStatus.step, true, 'Local runtime stopped unexpectedly');
      dialog.showErrorBox('MINA Runtime', `The local runtime stopped unexpectedly (exit code ${code}).`);
    }
  });
  return executable;
}

async function createWindow() {
  const token = app.isPackaged ? crypto.randomBytes(32).toString('hex') : null;
  if (startup.signal.aborted) return;
  // Start the sidecar before constructing the window, which can take time
  // on a busy machine. Only the Studio navigation waits for its health check.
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
    icon: path.join(__dirname, 'mina-icon.svg'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  let splashLoadedAt;
  const splash = mainWindow.loadFile(path.join(__dirname, 'startup.html')).then(() => {
    splashLoadedAt = performance.now();
  }, () => {});
  mainWindow.removeMenu();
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
    mainWindow.webContents.send('mina:request-window-close');
  });
  let runtimePort;
  try {
    runtimePort = await portReady;
  } catch (error) {
    throw new Error(`${error.message}\nStartup log: ${runtimeLogPath}\n${logTail(runtimeLogPath)}`);
  }
  const origin = `http://127.0.0.1:${runtimePort}`;
  if (token) protectStudioRequests(mainWindow.webContents, origin, token);
  await healthReady(runtimePort, executable, startup.signal, token);
  if (mainWindow.isDestroyed()) return;
  mainWindow.webContents.once('render-process-gone', (_event, details) => {
    if (app.isQuitting || !['crashed', 'oom', 'abnormal-exit', 'launch-failed', 'integrity-failure'].includes(details.reason)) return;
    const body = JSON.stringify('studio.renderer_crash');
    const request = http.request(`${origin}/api/studio-diagnostics/events`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body), ...(token ? { [header]: token } : {}) },
    }, response => response.resume());
    request.setTimeout(1000, () => request.destroy());
    request.on('error', () => {});
    request.end(body);
  });
  runtimeReady = true;
  recordStartup('Runtime ready');
  publishStartup(2);
  // This navigation may replace an unfinished splash on a fast launch.
  await mainWindow.loadURL(token ? origin : process.env.MINA_DEV_URL || origin);
  if (mainWindow.isDestroyed()) return;
  rendererReady = true;
  await splash;
  if (splashLoadedAt !== undefined) recordStartup('Startup page loaded', splashLoadedAt);
  recordStartup('Studio page loaded');
  if (!startupStatus.failed) publishStartup(3);
}

registerExportSave(ipcMain, dialog, () => mainWindow);

ipcMain.handle('mina:select-archive-output', async (_event, options = {}) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    title: options.title || 'Choose archive output file',
    defaultPath: options.filename || 'application.ear',
    filters: options.filters || [{ name: 'MINA archive', extensions: ['ear', 'mpkg', 'zip', 'tar.gz'] }],
  });
  if (result.canceled || !result.filePath) return null;
  return result.filePath;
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
  const packaging = layout.packaging ? readJson(layout.packaging, 'packaging') : {};
  const tasks = taskFiles.map((item) => readJson(item, 'task'));
  tasks.forEach((task) => (task.activities || []).forEach((activity) => {
    const artifact = activity.config && activity.config.projectArtifact;
    if (artifact) activity.config.artifactPath = path.join(folderPath, relativePath(artifact, 'project artifact'));
  }));
  const project = { ...metadata, layout: undefined, tasks, resources: resourceFiles.map((item) => readJson(item, 'resource')), schemas, properties, packaging };
  delete project.layout;
  return { path: folderPath, name: path.basename(folderPath), project, kind: 'folder' };
};

ipcMain.handle('mina:save-project-folder', async (_event, options) => {
  let folderPath = options.path;
  if (!folderPath) {
    const result = await dialog.showOpenDialog(mainWindow, {
      title: 'Choose where to save the MINA project folder',
      buttonLabel: 'Select folder',
      properties: ['openDirectory', 'createDirectory'],
    });
    if (result.canceled || !result.filePaths[0]) return null;
    const parent = result.filePaths[0];
    const folderName = safeProjectPart(options.folderName, 'MINAProject');
    folderPath = path.basename(parent).toLowerCase() === folderName.toLowerCase() ? parent : path.join(parent, folderName);
  }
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
  const savedPaths = [...taskFiles, ...resourceFiles, ...propertyFiles, ...schemaFiles, ...schemaFiles.map(relative => `${relative}.meta.json`)].map(relative => relative.toLowerCase());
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
    if (!source || !fs.existsSync(source) || !fs.statSync(source).isFile()) return;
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
  const metadata = { ...project, tasks: undefined, resources: undefined, schemas: undefined, properties: undefined, packaging: undefined, process: undefined,
    layout: { format: 'mina-folder-project', version: 1, tasks: taskFiles, resources: resourceFiles, schemas: schemaFiles, properties: propertyFiles, packaging: 'packaging/packaging.json' } };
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
  return folderPath;
});

ipcMain.handle('mina:open-file', async (_event, fileType) => {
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
  const filePath = result.filePaths[0];
  return { path: filePath, name: path.basename(filePath), bytes: [...await fs.promises.readFile(filePath)], kind: 'file' };
});

ipcMain.handle('mina:open-utility-file', async (_event, options = {}) => {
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

ipcMain.handle('mina:read-utility-file-chunk', async (_event, options = {}) => {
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

ipcMain.handle('mina:save-utility-file-window', async (_event, options = {}) => {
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

ipcMain.handle('mina:save-utility-file-as', async (_event, options = {}) => {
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

ipcMain.handle('mina:close-utility-file', (_event, id) => utilityFiles.delete(String(id || '')));
ipcMain.handle('mina:exit', () => {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.close();
  return true;
});
ipcMain.handle('mina:complete-window-close', (event) => {
  if (!mainWindow || mainWindow.isDestroyed()) return true;
  if (event.sender !== mainWindow.webContents || event.senderFrame !== mainWindow.webContents.mainFrame)
    throw new Error('Untrusted window close request');
  windowCloseApproved = true;
  mainWindow.close();
  return true;
});

ipcMain.handle('mina:open-project-folder', async () => {
  const result = await dialog.showOpenDialog(mainWindow, { title: 'Open MINA project folder', buttonLabel: 'Open folder', properties: ['openDirectory'] });
  if (result.canceled || !result.filePaths[0]) return null;
  return readProjectFolder(result.filePaths[0]);
});

ipcMain.handle('mina:open-project-source', async () => {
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
    return readProjectFolder(result.filePaths[0]);
  }
  const result = await dialog.showOpenDialog(mainWindow, { title: 'Open MINA project file', properties: ['openFile'], filters: [{ name: 'MINA Project', extensions: ['mpackage', 'mpkg', 'ifproject', 'ifpackage', 'zip', 'json', 'bwp'] }] });
  if (result.canceled || !result.filePaths[0]) return null;
  const filePath = result.filePaths[0];
  return { path: filePath, name: path.basename(filePath), bytes: [...await fs.promises.readFile(filePath)], kind: 'file' };
});

ipcMain.handle('mina:select-code-artifact', async (_event, kind) => {
  const filters = kind === 'python'
    ? [{ name: 'Python module or package', extensions: ['py', 'zip', 'whl'] }]
    : [{ name: 'Java class or library', extensions: ['jar', 'class', 'java'] }];
  const result = await dialog.showOpenDialog(mainWindow, { properties: ['openFile'], filters });
  if (result.canceled || !result.filePaths[0]) return null;
  const filePath = result.filePaths[0];
  return { path: filePath, name: path.basename(filePath), kind };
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
    mainWindow.webContents.send('mina:request-window-close');
    return;
  }
  app.isQuitting = true;
  startup.abort();
  if (runtimeProcess && !runtimeProcess.killed) runtimeProcess.kill();
});
