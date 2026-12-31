const { contextBridge, ipcRenderer } = require('electron');

// Studio's origin changes with the runtime port on every launch, so keep
// localStorage (fonts, theme, layout, remembered save folders) in the user's
// profile: restore it before Studio's scripts run and save it when it changes.
if (/^https?:$/.test(location.protocol)) {
  try {
    const saved = ipcRenderer.sendSync('mina:renderer-storage-load') || {};
    for (const [key, value] of Object.entries(saved)) {
      if (typeof value === 'string' && localStorage.getItem(key) === null) localStorage.setItem(key, value);
    }
  } catch { /* A missing copy only means default preferences. */ }
  let last = '';
  const save = () => {
    try {
      const snapshot = {};
      for (let index = 0; index < localStorage.length; index += 1) {
        const key = localStorage.key(index);
        if (key !== null) snapshot[key] = localStorage.getItem(key);
      }
      const text = JSON.stringify(snapshot);
      if (text !== last) {
        last = text;
        ipcRenderer.send('mina:renderer-storage-save', snapshot);
      }
    } catch { /* Storage may be unavailable while the page unloads. */ }
  };
  setInterval(save, 3000);
  window.addEventListener('pagehide', save);
  window.addEventListener('beforeunload', save);
}

let installedPaletteGroups = null;
let paletteGroupsUserManaged = false;
if (/^https?:$/.test(location.protocol)) {
  try { installedPaletteGroups = ipcRenderer.sendSync('mina:installed-groups'); } catch { installedPaletteGroups = null; }
  try { paletteGroupsUserManaged = ipcRenderer.sendSync('mina:groups-user-managed') === true; } catch { paletteGroupsUserManaged = false; }
}

contextBridge.exposeInMainWorld('minaDesktop', {
  isDesktop: true,
  // Activity groups chosen in setup; null when every group is installed.
  installedPaletteGroups,
  // macOS and Linux: true when this user chooses transports in Studio (no administrator choice).
  paletteGroupsUserManaged,
  // Save the transport choice (null = all); Studio reloads to apply it.
  setInstalledPaletteGroups: (groups) => ipcRenderer.invoke('mina:set-installed-groups', groups),
  getAppInfo: () => ipcRenderer.invoke('mina:app-info'),
  getStartupStatus: () => ipcRenderer.invoke('mina:get-startup-status'),
  onStartupStatus: (listener) => {
    const callback = (_event, status) => listener(status);
    ipcRenderer.on('mina:startup-status', callback);
    return () => ipcRenderer.removeListener('mina:startup-status', callback);
  },
  getRuntimeRecovery: () => ipcRenderer.invoke('mina:get-runtime-recovery'),
  restartRuntime: () => ipcRenderer.invoke('mina:restart-runtime'),
  onRuntimeRecovery: (listener) => {
    const callback = (_event, status) => listener(status);
    ipcRenderer.on('mina:runtime-recovery', callback);
    return () => ipcRenderer.removeListener('mina:runtime-recovery', callback);
  },
  saveFile: (options) => ipcRenderer.invoke('mina:save-file', options),
  selectArchiveOutput: (options) => ipcRenderer.invoke('mina:select-archive-output', options),
  saveProjectFolder: (options) => ipcRenderer.invoke('mina:save-project-folder', options),
  openProject: (fileType) => ipcRenderer.invoke('mina:open-file', fileType),
  openProjectFolder: () => ipcRenderer.invoke('mina:open-project-folder'),
  openProjectSource: () => ipcRenderer.invoke('mina:open-project-source'),
  lockProjectLocation: (options) => ipcRenderer.invoke('mina:lock-project-location', options),
  releaseProjectLocation: (target) => ipcRenderer.invoke('mina:release-project-location', target),
  onProjectLockLost: (listener) => {
    const callback = (_event, lost) => listener(lost);
    ipcRenderer.on('mina:project-lock-lost', callback);
    return () => ipcRenderer.removeListener('mina:project-lock-lost', callback);
  },
  selectCodeArtifact: (kind) => ipcRenderer.invoke('mina:select-code-artifact', kind),
  openUtilityFile: (options) => ipcRenderer.invoke('mina:open-utility-file', options),
  readUtilityFileChunk: (options) => ipcRenderer.invoke('mina:read-utility-file-chunk', options),
  saveUtilityFileWindow: (options) => ipcRenderer.invoke('mina:save-utility-file-window', options),
  saveUtilityFileAs: (options) => ipcRenderer.invoke('mina:save-utility-file-as', options),
  closeUtilityFile: (id) => ipcRenderer.invoke('mina:close-utility-file', id),
  platform: process.platform,
  exit: () => ipcRenderer.invoke('mina:exit'),
  completeWindowClose: () => ipcRenderer.invoke('mina:complete-window-close'),
  onWindowCloseRequested: (listener) => {
    // Acknowledge only after Studio handled the request. Without the
    // acknowledgement the main process lets the native close proceed.
    const callback = () => {
      listener();
      ipcRenderer.send('mina:window-close-acknowledged');
    };
    ipcRenderer.on('mina:request-window-close', callback);
    return () => ipcRenderer.removeListener('mina:request-window-close', callback);
  },
});
