import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const read = path => readFile(new URL(path, import.meta.url), 'utf8');

test('every MYPYUnit sample card opens valid project tasks and named suite cases', async () => {
  const [source, projectJson, suiteJson] = await Promise.all([
    read('../src/mypyUnitSampleCards.ts'),
    read('../public/samples/mypyunit-test-workbench.json'),
    read('../public/samples/mypyunit-test-workbench-suite.json'),
  ]);
  const {mypyUnitSampleCards} = await import('data:text/javascript,' + encodeURIComponent(source));
  const tasks = new Set(JSON.parse(projectJson).tasks.map(task => task.id));
  const cases = JSON.parse(suiteJson).cases;
  const byName = new Map(cases.map(item => [item.name, item]));
  assert.equal(byName.size, cases.length);
  const referenced = new Set();
  for (const card of mypyUnitSampleCards) {
    assert.ok(card.cases.length, card.title);
    for (const name of card.cases) {
      assert.ok(tasks.has(byName.get(name)?.task), name);
      referenced.add(name);
    }
  }
  assert.deepEqual(referenced, new Set(byName.keys()));
});
