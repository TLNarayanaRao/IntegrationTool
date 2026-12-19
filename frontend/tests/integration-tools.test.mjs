import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/integrationToolMath.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { convertBytes, planRetries } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('encodes UTF-8 and preserves arbitrary bytes across Base64, Base64URL, and hex', () => {
  const payload = 'order café 😀';
  const encoded = convertBytes(payload, 'text', 'base64');
  assert.equal(encoded.output, Buffer.from(payload).toString('base64'));
  assert.equal(encoded.byteCount, Buffer.byteLength(payload));
  assert.equal(convertBytes(encoded.output, 'base64', 'text').output, payload);
  assert.equal(convertBytes('fb ff', 'hex', 'base64').output, '+/8=');
  assert.equal(convertBytes('fb ff', 'hex', 'base64url').output, '-_8');
  assert.deepEqual(convertBytes('-_8=', 'base64url', 'hex'), { output: 'fbff', byteCount: 2 });
  assert.equal(convertBytes('efbbbf41', 'hex', 'text').output, '\uFEFFA');
});

test('reports malformed encodings and binary input that cannot be decoded as UTF-8', () => {
  for (const input of ['+++_', 'YQ=', 'YRx=', 'A']) assert.throws(() => convertBytes(input, 'base64', 'hex'), /valid Base64/);
  assert.throws(() => convertBytes('abc', 'hex', 'base64'), /complete pairs/);
  assert.throws(() => convertBytes('ff', 'hex', 'text'), /not valid UTF-8/);
  assert.throws(() => convertBytes('\ud800', 'text', 'hex'), /incomplete Unicode/);
});

test('retry plans count the initial attempt and cap subsequent exponential delays', () => {
  const plan = planRetries({ retries: 3, timeoutMs: 100, delayMs: 50, maxDelayMs: 120, backoff: 'exponential', deadlineMs: 650 });
  assert.deepEqual(plan.attempts.map(({ waitMs }) => waitMs), [0, 50, 100, 120]);
  assert.deepEqual(plan.attempts.map(({ startMs }) => startMs), [0, 150, 350, 570]);
  assert.equal(plan.elapsedMs, 670);
  assert.equal(plan.remainingMs, -20);
});

test('fixed retry schedules support no retries and an exact deadline', () => {
  const inputs = { retries: 2, timeoutMs: 100, delayMs: 50, maxDelayMs: 1000, backoff: 'fixed', deadlineMs: 400 };
  assert.equal(planRetries(inputs).remainingMs, 0);
  assert.equal(planRetries({ ...inputs, retries: 0 }).elapsedMs, 100);
  assert.throws(() => planRetries({ ...inputs, retries: 31 }), /0–30 retries/);
});

test('Tools is sorted and Samples covers every menu option', async () => {
  const main = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  const commands = main.match(/const toolCommands: StudioCommand\[\] = \[([\s\S]*?)\n  \]\.sort/)?.[1];
  const menuTools = main.match(/const menuToolCommands: StudioCommand\[\] = \[([\s\S]*?)\n  \]\.sort/)?.[1];
  const windowCommands = main.match(/const windowCommands: StudioCommand\[\] = \[([\s\S]*?)\n  \];/)?.[1];
  assert.ok(commands && menuTools && windowCommands);
  for (const label of ['XML Editor', 'JSON Editor', 'Compare Files', 'Large File Viewer', 'URL Inspector', 'CSV Preview', 'Schedule Lab', 'Payload Budget', 'Payload Masking', 'Event Fixture Lab', 'Encoding Lab', 'Retry Planner', 'Timestamp Converter', 'JSON Lines Validator', 'Password Encryption']) {
    assert.ok(commands.includes(`label: "${label}"`), label);
    assert.ok(!windowCommands.includes(`label: "${label}"`), label);
  }
  const added = ['TCP Port Check', 'JSON Pointer Inspector', 'Line Ending Converter', 'Query String Builder', 'Checksum', 'UUID Generator', 'Record Join Preview', 'Record Set Diff'];
  assert.deepEqual([...menuTools.matchAll(/label: "([^"]+)"/g)].map(([, label]) => label), added);
  assert.equal((main.match(/\.sort\(\(left, right\) => left\.label\.localeCompare\(right\.label, "en"\)\);/g) || []).length, 2);
  const sampleSource = await readFile(new URL('../src/toolSamples.ts', import.meta.url), 'utf8');
  const samples = [...sampleSource.matchAll(/\{ tool: "([^"]+)", name: "([^"]+)", steps:/g)];
  const sampleLabels = samples.map(([, , name]) => name);
  assert.equal(new Set(samples.map(([, tool]) => tool)).size, sampleLabels.length);
  const commandTargets = new Map([...menuTools.concat(commands).matchAll(/label: "([^"]+)".*?setDeveloperTool\("([^"]+)"\)/g)]
    .map(([, label, tool]) => [label, tool]));
  for (const [, tool, name] of samples) assert.equal(tool, commandTargets.get(name), name);
  const expected = [...added, ...[...commands.matchAll(/label: "([^"]+)"/g)].map(([, label]) => label)];
  assert.deepEqual(sampleLabels, expected.sort((left, right) => left.localeCompare(right, "en")));
  assert.match(menuTools, /\.\.\.toolCommands,\s*$/);
  for (const label of added) assert.ok(!commands.includes(`label: "${label}"`), label);
  assert.match(main, /\["Run", "run", runCommands\],\s*\["Tools", "tools", menuToolCommands\]/);
  assert.match(main, /<StudioRibbon[\s\S]*?tools=\{toolCommands\}/);
  const palette = main.match(/const commandGroups = commandsOpen \? \[([\s\S]*?)\n  \] : \[\];/)?.[1];
  assert.ok(palette);
  assert.doesNotMatch(palette, /(?:menuToolCommands|toolCommands)/);
});
