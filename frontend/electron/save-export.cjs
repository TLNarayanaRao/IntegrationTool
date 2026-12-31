const fs = require('node:fs/promises');
const path = require('node:path');
const { randomUUID } = require('node:crypto');

const defaultFilters = [{ name: 'MINA file', extensions: ['mpackage', 'mpkg', 'ifproject', 'ifpackage', 'zip', 'json'] }];

function sanitizeFilters(filters) {
  if (!Array.isArray(filters)) return defaultFilters;
  const cleaned = filters.slice(0, 10).map((filter) => ({
    name: String(filter?.name || 'Files').slice(0, 80),
    extensions: (Array.isArray(filter?.extensions) ? filter.extensions : [])
      .map((value) => String(value).replace(/^\./, ''))
      .filter((value) => /^[A-Za-z0-9*]+(?:\.[A-Za-z0-9]+)?$/.test(value)).slice(0, 20),
  })).filter((filter) => filter.extensions.length);
  return cleaned.length ? cleaned : defaultFilters;
}

// The renderer may only name a destination the main process already obtained
// from a native dialog in this session (an opened project file, an earlier
// save or a selected archive output). Any other path only pre-fills the
// save dialog, so a compromised renderer cannot write arbitrary files.
function registerExportSave(ipcMain, dialog, getWindow, access) {
  ipcMain.handle('mina:save-file', async (event, options = {}) => {
    if (!access.trusted(event)) throw new Error('Untrusted file save request');
    const requested = typeof options.path === 'string' && options.path.trim() ? options.path : '';
    let filePath = requested && access.isApproved(requested) ? requested : '';
    if (!filePath) {
      const result = await dialog.showSaveDialog(getWindow(), {
        defaultPath: requested || path.basename(String(options.filename || 'project.mpackage')),
        filters: sanitizeFilters(options.filters),
      });
      if (result.canceled || !result.filePath) return null;
      filePath = result.filePath;
    }
    const directory = path.dirname(filePath);
    const bytes = options.bytes instanceof Uint8Array
      ? Buffer.from(options.bytes.buffer, options.bytes.byteOffset, options.bytes.byteLength)
      : Buffer.from(options.bytes || []);
    await fs.mkdir(directory, { recursive: true });
    // Refuses a project file that another user has open.
    const unlock = access.lock?.(filePath);
    const temporary = path.join(directory, `.mina-export-${randomUUID()}.tmp`);
    try {
      await fs.writeFile(temporary, bytes, { flag: 'wx' });
      await fs.rename(temporary, filePath);
    } catch (error) {
      await fs.unlink(temporary).catch(() => {});
      throw error;
    } finally { unlock?.(); }
    access.approve(filePath);
    return filePath;
  });
}

module.exports = { registerExportSave };
