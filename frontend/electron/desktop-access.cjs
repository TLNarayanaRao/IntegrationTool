const readline = require('node:readline');

const header = 'X-MINA-Desktop-Token';

function waitForPort(child, signal, timeoutMs) {
  return new Promise((resolve, reject) => {
    const output = readline.createInterface({ input: child.stdout });
    const timer = setTimeout(() => finish(new Error('The local runtime did not announce its port.')), timeoutMs);
    const abort = () => finish(signal.reason);
    const error = (reason) => finish(reason);
    const ended = (code) => finish(new Error(`The local runtime exited before announcing its port (code ${code}).`));
    function finish(reason, port) {
      clearTimeout(timer);
      output.removeAllListeners('line');
      output.close();
      signal.removeEventListener('abort', abort);
      child.removeListener('error', error);
      child.removeListener('exit', ended);
      if (reason) reject(reason);
      else resolve(port);
    }
    output.on('line', (line) => {
      const match = /^MINA_DESKTOP_PORT=(\d{1,5})$/.exec(line);
      if (match && Number(match[1]) > 0 && Number(match[1]) <= 65535) finish(null, Number(match[1]));
    });
    child.once('exit', ended);
    child.once('error', error);
    if (signal.aborted) abort();
    else signal.addEventListener('abort', abort, { once: true });
  });
}

// `token` may be a function: a restarted runtime has a new token.
function protectStudioRequests(contents, origin, token) {
  const controller = contents.session.webRequest;
  controller.onBeforeSendHeaders({ urls: ['<all_urls>'] }, (details, callback) => {
    const url = new URL(details.url);
    // Chromium can retain custom headers on redirects. Strip the credential
    // before deciding whether this particular hop is still authorized.
    for (const name of Object.keys(details.requestHeaders)) {
      if (name.toLowerCase() === header.toLowerCase()) delete details.requestHeaders[name];
    }
    if (details.webContentsId === contents.id && url.origin === origin &&
        (!details.initiatorOrigin || details.initiatorOrigin === origin) &&
        (url.pathname === '/api' || url.pathname.startsWith('/api/'))) {
      const current = typeof token === 'function' ? token() : token;
      if (current) details.requestHeaders[header] = current;
    }
    callback({ requestHeaders: details.requestHeaders });
  });
  contents.on('will-navigate', (event, url) => {
    if (new URL(event.url || url).origin !== origin) event.preventDefault();
  });
}

// Only web pages may leave Studio, and only through the system browser.
function isExternalWebUrl(value) {
  try {
    const url = new URL(String(value));
    return url.protocol === 'http:' || url.protocol === 'https:';
  } catch {
    return false;
  }
}

function originOf(value) {
  try { return new URL(String(value)).origin; } catch { return null; }
}

// Applied to every webContents the app creates. New windows never inherit
// the preload bridge: Studio links open in the user's default browser.
function guardWebContents(contents, openExternal) {
  contents.setWindowOpenHandler(({ url }) => {
    if (isExternalWebUrl(url)) Promise.resolve(openExternal(url)).catch(() => {});
    return { action: 'deny' };
  });
  contents.on('will-attach-webview', (event) => event.preventDefault());
}

// Keeps the Studio window on its own origin in development and packaged
// builds. Other web links are handed to the system browser.
function guardNavigation(contents, allowedOrigins, openExternal) {
  const check = (event, url) => {
    const target = event?.url || url;
    const origin = originOf(target);
    if (origin && origin !== 'null' && allowedOrigins().has(origin)) return;
    event.preventDefault();
    if (isExternalWebUrl(target)) Promise.resolve(openExternal(target)).catch(() => {});
  };
  contents.on('will-navigate', check);
  contents.on('will-redirect', (event, url, _inPlace, isMainFrame) => {
    if (isMainFrame === false) return;
    const origin = originOf(event?.url || url);
    if (!origin || !allowedOrigins().has(origin)) event.preventDefault();
  });
}

// IPC is accepted only from the Studio window's main frame on an app origin.
function isTrustedSender(event, window, allowedOrigins, allowedUrls = []) {
  if (!window || window.isDestroyed() || !event || event.sender !== window.webContents) return false;
  const frame = event.senderFrame;
  if (!frame || frame !== window.webContents.mainFrame) return false;
  const url = String(frame.url || '');
  if (allowedUrls.includes(url)) return true;
  const origin = originOf(url);
  return !!origin && origin !== 'null' && allowedOrigins().has(origin);
}

// Ask the runtime to shut down by closing its standard input (the runtime's
// lifeline, see backend/run_sidecar.py), so it stops listeners, JVM bridges and
// SAP sessions itself. A runtime that has not exited after graceMs is killed.
function stopRuntime(child, graceMs = 8000) {
  return new Promise((resolve) => {
    if (!child || child.exitCode !== null || child.signalCode !== null) {
      resolve('exited');
      return;
    }
    const timer = setTimeout(() => {
      try { child.kill(); } catch { /* Already gone. */ }
      resolve('killed');
    }, graceMs);
    child.once('exit', () => {
      clearTimeout(timer);
      resolve('exited');
    });
    try {
      if (child.stdin && !child.stdin.destroyed) child.stdin.end();
      else child.kill();
    } catch {
      try { child.kill(); } catch { /* Already gone. */ }
    }
  });
}

// Appends runtime output to the startup log without letting a long session
// (for example a connector library that logs every few seconds while a broker
// is down) grow it without bound. The previous part is kept as <file>.1.
function appendBoundedLog(fileSystem, filePath, text, maxBytes = 5 * 1024 * 1024) {
  try {
    let size = 0;
    try { size = fileSystem.statSync(filePath).size; } catch { size = 0; }
    if (size && size + Buffer.byteLength(String(text)) > maxBytes) {
      fileSystem.renameSync(filePath, `${filePath}.1`);
    }
    fileSystem.appendFileSync(filePath, text);
  } catch { /* Logging must never stop Studio. */ }
}

// Studio needs clipboard access and file pickers. Camera, microphone,
// location, notifications, HID/serial/USB and the like are refused, and no
// permission is granted to a page outside the Studio origins.
const studioPermissions = new Set(['clipboard-read', 'clipboard-sanitized-write', 'fileSystem', 'fullscreen']);
function guardPermissions(session, allowedOrigins) {
  const allowed = (permission, url) => {
    const origin = originOf(url);
    return studioPermissions.has(permission) && !!origin && origin !== 'null' && allowedOrigins().has(origin);
  };
  session.setPermissionRequestHandler((contents, permission, callback, details) => {
    callback(allowed(permission, details?.requestingUrl || contents?.getURL?.()));
  });
  session.setPermissionCheckHandler((_contents, permission, requestingOrigin, details) =>
    allowed(permission, details?.requestingUrl || requestingOrigin));
}

module.exports = {
  header, waitForPort, protectStudioRequests, isExternalWebUrl, guardWebContents, guardNavigation, isTrustedSender,
  stopRuntime, appendBoundedLog, guardPermissions,
};
