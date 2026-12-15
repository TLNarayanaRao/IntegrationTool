import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/integrationUtilityHelpers.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const {
  buildQueryString, calculateChecksum, checksumAlgorithms, checksumByteLimit, expectedChecksum, generateUuidBatch,
} = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('query builder preserves repeated names and empty values while escaping reserved characters', () => {
  const rows = [{ name: 'tag', value: 'café & tea' }, { name: 'tag', value: '' }, { name: 'a+b', value: 'x=y#z' }];
  assert.equal(buildQueryString(rows, true), '?tag=caf%C3%A9%20%26%20tea&tag=&a%2Bb=x%3Dy%23z');
  assert.equal(buildQueryString(rows, false), '?tag=caf%C3%A9+%26+tea&tag=&a%2Bb=x%3Dy%23z');
  assert.throws(() => buildQueryString([{ name: '', value: 'exists' }], true), /name for parameter 1/);
  assert.throws(() => buildQueryString([{ name: '\ud800', value: '\udc00' }], true), /incomplete Unicode/);
});

test('all checksum algorithms preserve file bytes and hash text as UTF-8', async () => {
  const file = new Uint8Array([0, 255, 10, 13, 0]);
  for (const algorithm of checksumAlgorithms) {
    const hash = input => createHash(algorithm.replace('-', '').toLowerCase()).update(input).digest('hex');
    assert.deepEqual(await calculateChecksum(new Blob([file]), algorithm), { hex: hash(file), byteCount: 5 });
    assert.deepEqual(await calculateChecksum('café\r\n', algorithm), { hex: hash('café\r\n'), byteCount: 7 });
    assert.equal(expectedChecksum(` ${hash(file).toUpperCase()} `, algorithm), hash(file));
  }
  assert.throws(() => expectedChecksum('abcd', 'SHA-256'), /64 hexadecimal/);
  await assert.rejects(calculateChecksum('é'.repeat(checksumByteLimit / 2 + 1), 'SHA-256'), /16 MiB/);
});

test('UUID batches use version 4 and the correct variant, with strict count bounds', () => {
  const ids = generateUuidBatch(100);
  assert.equal(ids.length, 100);
  assert.equal(new Set(ids).size, 100);
  for (const id of ids) assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  for (const count of [0, 1.5, 101, NaN]) assert.throws(() => generateUuidBatch(count), /whole number/);
});
