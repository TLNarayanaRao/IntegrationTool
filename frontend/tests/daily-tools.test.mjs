import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/dailyToolHelpers.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { inspectHttpUrl, previewDelimited, convertLineEndings, LINE_ENDING_FILE_LIMIT } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('counts mixed line endings and preserves the BOM and trailing-newline state', () => {
  assert.deepEqual(convertLineEndings('\ufefffirst\r\nsecond\rthird\nlast', 'LF'), {
    counts: { CRLF: 1, LF: 1, CR: 1 }, output: '\ufefffirst\nsecond\nthird\nlast',
  });
  assert.equal(convertLineEndings('café\n\n', 'CRLF').output, 'café\r\n\r\n');
  assert.equal(convertLineEndings('single line', 'CRLF').output, 'single line');
  assert.throws(() => convertLineEndings('a\0b', 'LF'), /NUL bytes/);
  assert.throws(() => convertLineEndings('é'.repeat(LINE_ENDING_FILE_LIMIT / 2 + 1), 'LF'), /2 MiB/);
});

test('URL inspection keeps duplicate parameters in order and decodes their values', () => {
  const result = inspectHttpUrl('https://example.test:8443/orders?tag=caf%C3%A9&tag=a+b&other=&q=a%2Bb#preview');
  assert.deepEqual(result.parameters, [['tag', 'café'], ['tag', 'a b'], ['other', ''], ['q', 'a+b']]);
  assert.deepEqual(result.parts, [['Origin', 'https://example.test:8443'], ['Path', '/orders'],
    ['Raw query', 'tag=caf%C3%A9&tag=a+b&other=&q=a%2Bb'], ['Fragment', 'preview']]);
  for (const invalid of ['/orders', 'ftp://example.test/a', 'https://u:p@example.test/a', 'https://example.test/a%ZZ'])
    assert.throws(() => inspectHttpUrl(invalid));
});

test('CSV preview preserves quoted delimiters, escaped quotes, and physical line positions', () => {
  const preview = previewDelimited('\ufeffid,description\r\n1,"a,b\r\nsaid ""hi"""\r\n2,last\r\n', ',');
  assert.deepEqual(preview.rows, [
    { line: 1, fields: ['id', 'description'] },
    { line: 2, fields: ['1', 'a,b\r\nsaid "hi"'] },
    { line: 4, fields: ['2', 'last'] },
  ]);
  assert.deepEqual(previewDelimited('left\t"right\tthere"', '\t').rows[0].fields, ['left', 'right\tthere']);
  assert.deepEqual(previewDelimited('a;b;', ';').rows[0].fields, ['a', 'b', '']);
  assert.throws(() => previewDelimited('a,b\n1,"not closed', ','), /line 2/);
});

test('CSV preview bounds the table to 100 records', () => {
  assert.equal(previewDelimited('x\n'.repeat(100), ',').truncated, false);
  const preview = previewDelimited('x\n'.repeat(101), ',');
  assert.equal(preview.rows.length, 100);
  assert.equal(preview.truncated, true);
});
