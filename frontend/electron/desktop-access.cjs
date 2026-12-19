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
      details.requestHeaders[header] = token;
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

module.exports = { header, waitForPort, protectStudioRequests, isExternalWebUrl, guardWebContents, guardNavigation, isTrustedSender };
