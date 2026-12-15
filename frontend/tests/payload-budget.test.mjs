import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/payloadBudgetMath.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { calculatePayloadBudget, utf8PayloadBytes } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('counts UTF-8 bytes and padded Base64 without double counting the envelope', () => {
  assert.equal(utf8PayloadBytes('Aé😀'), 7);
  assert.equal(utf8PayloadBytes('a\r\nb'), 4);
  for (const [input, expected] of [[0, 0], [1, 4], [2, 4], [3, 4], [4, 8]]) {
    const [raw, base64] = calculatePayloadBudget(input, 2);
    assert.equal(raw.total, input + 2);
    assert.equal(base64.total, expected + 2);
  }
});

test('reports remaining bytes and the maximum raw input for each encoding', () => {
  assert.deepEqual(calculatePayloadBudget(7, 2, 10), [
    { label: 'Raw', bytes: 7, total: 9, remaining: 1, maxPayload: 8 },
    { label: 'Base64', bytes: 12, total: 14, remaining: -4, maxPayload: 6 },
  ]);
  assert.equal(calculatePayloadBudget(0, 3, 2)[0].remaining, -1);
  assert.equal(calculatePayloadBudget(0, 3, 2)[0].maxPayload, undefined);
});

test('rejects invalid and overflowing byte counts', () => {
  for (const overhead of [-1, 1.5, Infinity, NaN]) assert.throws(() => calculatePayloadBudget(0, overhead));
  assert.throws(() => calculatePayloadBudget(Number.MAX_SAFE_INTEGER, 4));
});
