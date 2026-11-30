const fs = require('node:fs/promises');
const path = require('node:path');
const { randomUUID } = require('node:crypto');

function registerExportSave(ipcMain, dialog, getWindow) {
  ipcMain.handle('mina:save-file', async (_event, options) => {
    let filePath = options.path;
    if (!filePath) {
      const result = await dialog.showSaveDialog(getWindow(), {
        defaultPath: options.filename,
        filters: options.filters || [{ name: 'MINA file', extensions: ['mpackage', 'mpkg', 'ifproject', 'ifpackage', 'ifpkg', 'zip', 'json'] }],
      });
      if (result.canceled || !result.filePath) return null;
      filePath = result.filePath;
    }
    const directory = path.dirname(filePath);
    const bytes = options.bytes instanceof Uint8Array
      ? Buffer.from(options.bytes.buffer, options.bytes.byteOffset, options.bytes.byteLength)
      : Buffer.from(options.bytes);
    await fs.mkdir(directory, { recursive: true });
    const temporary = path.join(directory, `.mina-export-${randomUUID()}.tmp`);
    try {
      await fs.writeFile(temporary, bytes, { flag: 'wx' });
      await fs.rename(temporary, filePath);
    } catch (error) {
      await fs.unlink(temporary).catch(() => {});
      throw error;
    }
    return filePath;
  });
}

module.exports = { registerExportSave };
