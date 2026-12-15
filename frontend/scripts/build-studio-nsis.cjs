const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { createRequire } = require('node:module')

// Keep Electron Builder's normal archive, signing, and uninstaller pipeline.
// Override the extraction step in a private copy of its templates for Studio.
const fromBuilder = createRequire(require.resolve('electron-builder'))
const nsis = fromBuilder('app-builder-lib/out/targets/nsis/nsisUtil')
const templates = fs.mkdtempSync(path.join(os.tmpdir(), 'mina-nsis-'))
process.on('exit', () => fs.rmSync(templates, { recursive: true, force: true }))
fs.cpSync(nsis.nsisTemplatesDir, templates, { recursive: true })

const include = path.join(templates, 'include', 'extractAppPackage.nsh')
const original = fs.readFileSync(include, 'utf8').replace(/\r\n/g, '\n')
const extraction = /(!macro extractUsing7za FILE\n)([\s\S]*?)(!macroend)/
if ([...original.matchAll(new RegExp(extraction.source, 'g'))].length !== 1 ||
    !original.match(extraction)[2].includes('CopyFiles /SILENT')) {
  throw new Error('The Electron Builder NSIS extraction template changed. Review the Studio stage hook before packaging.')
}
fs.writeFileSync(include, original.replace(extraction, (_, start, body, end) =>
  start + '!ifmacrodef MinaInstallStagedPayload\n  !insertmacro MinaInstallStagedPayload "${FILE}"\n!else\n' +
  body + '!endif\n' + end))
nsis.nsisTemplatesDir = templates
require('electron-builder/out/cli/cli.js')
