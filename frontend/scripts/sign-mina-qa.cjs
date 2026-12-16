// Use only the selected user's QA key. Do not re-sign third-party runtimes.
const {execFileSync} = require('node:child_process')
const {basename} = require('node:path')

module.exports = async function sign({path, hash}) {
  const file = basename(path)
  if (!/^(?:MINA Studio|MINA Control Plane|MINARuntime|MINAWorker|elevate|MINA(?:Studio|ControlPlane)-[\w.+-]+-Setup(?:\.__uninstaller)?)\.exe$/i.test(file)) return
  const {MINA_QA_SIGNER_THUMBPRINT: thumbprint, MINA_QA_SIGNTOOL: tool} = process.env
  if (hash !== 'sha256' || !tool || !/^[a-f0-9]{40}$/i.test(thumbprint || '')) {
    throw new Error('Missing MINA QA signer configuration or invalid digest')
  }
  execFileSync(tool, ['sign', '/sha1', thumbprint, '/fd', 'SHA256', '/tr',
    'http://timestamp.digicert.com', '/td', 'SHA256', path], {stdio: 'inherit', windowsHide: true})
}
