// Waits until a local page answers, then exits (desktop:dev starts Electron after Vite).
// Usage: node scripts/wait-for-url.mjs <url> [timeout-seconds]
const [url, seconds = '120'] = process.argv.slice(2)
if (!url || !(Number(seconds) > 0)) {
  console.error('Usage: node scripts/wait-for-url.mjs <url> [timeout-seconds]')
  process.exit(2)
}
const deadline = Date.now() + Number(seconds) * 1000
let ready = false
while (!ready && Date.now() < deadline) {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(2000) })
    await response.body?.cancel()
    ready = response.ok
  } catch { /* not listening yet */ }
  if (!ready) await new Promise(resolve => setTimeout(resolve, 250))
}
if (!ready) {
  console.error(`${url} did not answer within ${seconds} s`)
  process.exitCode = 1
}
