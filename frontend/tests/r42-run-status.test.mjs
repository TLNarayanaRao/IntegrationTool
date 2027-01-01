// The header and the status bar name what a Run is doing now.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const main = readFileSync(new URL('../src/main.tsx', import.meta.url), 'utf8');
const label = new Function('executionStatus', 'busy', `return ${main.match(/const executionStatusLabel = ([\s\S]*?);/)[1]}`);

test('a job that runs is not called Starting, although its Run request is still open', () => {
  assert.equal(label('running', true), 'Running');
  assert.equal(label('running', false), 'Running');
  assert.equal(label(undefined, true), 'Starting');
  assert.equal(label('starting', false), 'Starting');
  assert.equal(label('completed', true), 'Starting'); // the state of the run before
  assert.equal(label('paused', true), 'Paused');
  assert.equal(label('listening', false), 'Listening');
  assert.match(main, /busy \? executionStatus === "running" \? "Running task" : "Preparing task" : ""/);
});
