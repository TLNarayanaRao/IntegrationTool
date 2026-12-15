import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const text = await readFile(new URL('../src/dataToolHelpers.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(text, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { convertTimestamp, validateJsonLines, JSON_LINES_MAX_BYTES } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('normalizes offsets and preserves exact pre-epoch fractions and large epochs', () => {
  assert.deepEqual(convertTimestamp('1970-01-01T00:00:00.250+01:00', 'iso'), {
    iso: '1969-12-31T23:00:00.250Z', milliseconds: '-3599750', seconds: '-3599.75',
  });
  assert.deepEqual(convertTimestamp('-0.001', 'seconds'), {
    iso: '1969-12-31T23:59:59.999Z', milliseconds: '-1', seconds: '-0.001',
  });
  assert.equal(convertTimestamp('8639999999999999', 'milliseconds').seconds, '8639999999999.999');
  assert.equal(convertTimestamp('2000-02-29T09:00:00Z', 'iso').iso, '2000-02-29T09:00:00.000Z');
});

test('rejects impossible dates, ambiguous offsets, and submillisecond epochs', () => {
  for (const value of ['2026-12-09T09:15:00', '2026-02-29T09:00:00Z', '1900-02-29T09:00:00Z',
    '2026-12-09T24:00:00Z', '2026-12-09T09:15:00+07:60']) assert.throws(() => convertTimestamp(value, 'iso'));
  assert.throws(() => convertTimestamp('0.0001', 'seconds'));
  assert.throws(() => convertTimestamp('1.2', 'milliseconds'));
  assert.throws(() => convertTimestamp('8640000000000001', 'milliseconds'));
});

test('reports exact line numbers and exports unchanged numeric values in order', () => {
  const first = '{"id":12345678901234567890}';
  const last = '{ "amount": 0.000000000000000000001 }';
  const input = `${first}\r\n\r\n{"broken"\r\n${last}\r\n`;
  const result = validateJsonLines(input, { ignoreBlank: true, objectsOnly: true });
  assert.deepEqual(result, { valid: 2, invalid: 1, blanks: 1, issues: [{ line: 3, message: 'Invalid JSON' }], output: `${first}\n${last}\n` });
});

test('handles metadata-free errors, value requirements, and diagnostic limits', () => {
  const input = '\ufeff{}\n\nnull\n1\n[]\n{}';
  const strict = validateJsonLines(input, { ignoreBlank: false, objectsOnly: true });
  assert.deepEqual(strict.issues.map(issue => issue.line), [1, 2, 3, 4, 5]);
  assert.equal(strict.issues[0].message, 'Unexpected byte order mark');
  assert.equal(strict.issues[1].message, 'Blank line');
  assert.equal(validateJsonLines(input, { ignoreBlank: true, objectsOnly: false }).valid, 4);
  const large = validateJsonLines('!\n'.repeat(130), { ignoreBlank: false, objectsOnly: false });
  assert.equal(large.invalid, 130);
  assert.equal(large.issues.length, 100);
  assert.throws(() => validateJsonLines('é'.repeat(JSON_LINES_MAX_BYTES / 2 + 1), { ignoreBlank: false, objectsOnly: false }), /2 MiB/);
});

test('hex editor preserves byte rows above 4 GiB and rejects malformed pairs', async () => {
  const source = await readFile(new URL('../src/FileUtilities.tsx', import.meta.url), 'utf8');
  const ast = ts.createSourceFile('FileUtilities.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const helpers = ast.statements.flatMap(statement => statement.declarationList?.declarations ?? [])
    .filter(declaration => ['bytesFromHexLines', 'hexLines'].includes(declaration.name.getText(ast)));
  const compiledHelpers = ts.transpileModule(helpers.map(declaration => 'export const ' + declaration.getText(ast)).join('\n'),
    { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
  const { bytesFromHexLines, hexLines } = await import('data:text/javascript;base64,' + Buffer.from(compiledHelpers).toString('base64'));
  const original = Uint8Array.from({ length: 19 }, (_, index) => index);
  const display = hexLines(original, 0x100000000);
  assert.match(display, /^100000000  00 01 02/);
  assert.deepEqual(bytesFromHexLines(display), original);
  assert.throws(() => bytesFromHexLines(display.replace('00 01', '00 zz')), /Invalid hexadecimal row/);
  assert.throws(() => bytesFromHexLines('00000000  00 a'), /Invalid hexadecimal row/);
});
