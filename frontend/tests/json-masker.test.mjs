import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/jsonMasker.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { maskJson, inspectJsonPointer, MAX_MASK_PAYLOAD_BYTES } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('inspects root, arrays, and escaped keys without rounding numeric identifiers', () => {
  const json = '{"orders":[{"a/b~1":12345678901234567890,"":null}],"*":0}';
  assert.equal(inspectJsonPointer(' ' + json + '\n', ''), json);
  assert.equal(inspectJsonPointer(json, '/orders/0/a~1b~01'), '12345678901234567890');
  assert.equal(inspectJsonPointer(json, '/orders/0/'), 'null');
  assert.equal(inspectJsonPointer(json, '/*'), '0');
  assert.throws(() => inspectJsonPointer(json, '/orders/00'), /No JSON value/);
  assert.throws(() => inspectJsonPointer(json, '/orders/-'), /No JSON value/);
  assert.throws(() => inspectJsonPointer(json, '/a~2'), /Enter a JSON Pointer/);
});

test('masks repeated fields while preserving identifiers, decimals, and formatting', () => {
  const input = '{\r\n  "customerId": 12345678901234567890, "orders": [\r\n    {"email": "a@site.test", "amount": 0.000000000000000000071},\r\n    {"email": "b@site.test", "amount": 1.0000e+24}\r\n  ]\r\n}';
  const result = maskJson(input, '/orders/*/email\r\n/orders/2/email', '"REDACTED"');
  assert.equal(result.output, input.replace('"a@site.test"', '"REDACTED"').replace('"b@site.test"', '"REDACTED"'));
  assert.equal(result.masks, 2);
  assert.deepEqual(result.paths.map(path => path.count), [2, 0]);
});

test('supports escaped keys, object wildcards, arrays, and exact case', () => {
  const input = '{"a/b":{"~foo":{"*":1, "other":2}}, "items":[{"ID":1},{"id":2}], "__proto__":{"constructor":1}}';
  const result = maskJson(input, '/a~1b/~0foo/~2\n/items/*/id\n/__proto__/*', 'null');
  assert.equal(result.masks, 3);
  assert.equal(result.output, '{"a/b":{"~foo":{"*":null, "other":2}}, "items":[{"ID":1},{"id":null}], "__proto__":{"constructor":null}}');
});

test('uses one write for overlapping or duplicate matches', () => {
  const input = '{"contact":{"phone":"123","address":"sensitive"}}';
  const result = maskJson(input, '/contact/phone\n/contact\n/contact', '{"synthetic":true}');
  assert.equal(result.masks, 1);
  assert.equal(result.output, '{"contact":{"synthetic":true}}');
});

test('reports no match, invalid JSON and ambiguous duplicate keys', () => {
  assert.equal(maskJson('{"id":1}', '/email', '0').masks, 0);
  assert.throws(() => maskJson('{"id":1,"\\u0069d":2}', '/id', '0'), /Duplicate JSON key/);
  assert.throws(() => maskJson('{"id":}', '/id', '0'), /not valid JSON/);
  assert.throws(() => maskJson('{"id":1}', '/id', 'text'), /valid replacement/);
  assert.throws(() => maskJson('{"id":1}', '/i~3d', '0'), /Invalid field path/);
  assert.throws(() => maskJson(`"${'é'.repeat(MAX_MASK_PAYLOAD_BYTES / 2)}"`, '/id', '0'), /2 MiB/);
});
