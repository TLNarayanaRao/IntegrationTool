// Adding many files stays quick: a chosen folder can hold the full 1,000.
import assert from 'node:assert/strict';
import test from 'node:test';
import { createServer } from 'vite';

const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
test.after(() => vite.close());
const files = await vite.ssrLoadModule('/src/resourceFiles.ts');

test('a folder with 1,000 files is added without a noticeable wait', context => {
  const many = Array.from({ length: 1000 }, (_, index) => ({ folder: `Files/F${index % 40}/G${index % 7}`, name: `file-${index}.txt`, content: 'eA==' }));
  const started = performance.now(), result = files.addFiles({}, many), time = performance.now() - started;
  context.diagnostic(`${Math.round(time)} ms`);
  assert.equal(result.error, '');
  assert.equal(result.project.files.length, 1000);
  assert.ok(time < 1500, `${time} ms`);
});

test('two chosen files with the same name both stay', () => {
  const same = { folder: 'Files', name: 'a.txt', content: 'eA==' };
  const { project } = files.addFiles({ files: [same] }, [same, { ...same, name: 'A.txt' }]);
  assert.deepEqual(project.files.map(file => file.name), ['a.txt', 'a-2.txt', 'A-3.txt']);
});
