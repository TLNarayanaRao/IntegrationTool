import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createServer } from 'node:http'
import { once } from 'node:events'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const script = fileURLToPath(new URL('../scripts/wait-for-url.mjs', import.meta.url))
const run = async (...args) => (await once(spawn(process.execPath, [script, ...args], { stdio: 'ignore' }), 'exit'))[0]

test('waits until the page answers successfully', async () => {
  let calls = 0
  const server = createServer((_, response) => { response.statusCode = ++calls < 3 ? 503 : 200; response.end('ok') })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  try {
    assert.equal(await run(`http://127.0.0.1:${server.address().port}`, '20'), 0)
    assert.equal(calls, 3)
  } finally { server.close() }
})

test('fails when nothing answers in time or no address is given', async () => {
  const server = createServer().listen(0, '127.0.0.1')
  await once(server, 'listening')
  const { port } = server.address()
  server.close()
  await once(server, 'close')
  assert.equal(await run(`http://127.0.0.1:${port}`, '1'), 1)
  assert.equal(await run(), 2)
})
