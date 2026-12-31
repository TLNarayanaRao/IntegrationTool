import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import test from 'node:test';

const require = createRequire(import.meta.url);
const { createProjectLocks, FOLDER_LOCK } = require('../electron/projectLocks.cjs');

const folder = () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mina-lock-'));
  fs.writeFileSync(path.join(dir, 'project.json'), '{}');
  return dir;
};
const studio = (user, extra = {}) => createProjectLocks({ user, host: 'shared-host', pid: extra.pid || 1000, isProcessAlive: () => true, ...extra });

test('a second user cannot open a project folder another user has open', () => {
  const dir = folder();
  const alice = studio('alice'), bob = studio('bob', { pid: 2000 });
  alice.acquire(dir, 'folder');
  assert.ok(fs.existsSync(path.join(dir, FOLDER_LOCK)));
  assert.throws(() => bob.acquire(dir, 'folder'), (error) => error.code === 'MINA_PROJECT_LOCKED' && /already open in MINA Studio by alice on shared-host/.test(error.message));
  alice.release(dir);
  assert.ok(!fs.existsSync(path.join(dir, FOLDER_LOCK)));
  bob.acquire(dir, 'folder');
  assert.throws(() => alice.acquire(dir, 'folder'), /by bob/);
});

test('project files are locked beside the file', () => {
  const dir = folder(), file = path.join(dir, 'orders.mpackage');
  fs.writeFileSync(file, 'zip');
  const alice = studio('alice'), bob = studio('bob', { pid: 2000 });
  alice.acquire(file, 'file');
  assert.ok(fs.existsSync(`${file}.mina-lock`));
  assert.throws(() => bob.acquire(file, 'file'), /orders\.mpackage is already open/);
  alice.releaseAll();
  bob.acquire(file, 'file');
});

test('reopening by the same user is allowed and does not need a release', () => {
  const dir = folder();
  const alice = studio('alice');
  assert.equal(alice.acquire(dir, 'folder').alreadyHeld, false);
  assert.equal(alice.acquire(dir, 'folder').alreadyHeld, true);
  // The same user's Studio restarted after a crash: a new process takes its own lock back.
  const restarted = studio('alice', { pid: 3000 });
  assert.equal(restarted.acquire(dir, 'folder').alreadyHeld, false);
});

test('a lock left by a Studio that is gone is taken over', () => {
  const dir = folder();
  studio('alice', { pid: 4242 }).acquire(dir, 'folder');
  // Same machine, process exited.
  const bob = studio('bob', { pid: 2000, isProcessAlive: (pid) => pid !== 4242 });
  bob.acquire(dir, 'folder');
  assert.match(fs.readFileSync(path.join(dir, FOLDER_LOCK), 'utf8'), /"user": "bob"/);
});

test('a lock from another machine is honoured until its heartbeat is stale', () => {
  const dir = folder();
  let clock = Date.parse('2026-12-21T10:00:00Z');
  const now = () => clock;
  const remote = createProjectLocks({ user: 'carol', host: 'other-host', pid: 1, now, isProcessAlive: () => false });
  remote.acquire(dir, 'folder');
  const bob = studio('bob', { now, isProcessAlive: () => false });
  clock += 4 * 60 * 1000;
  assert.throws(() => bob.acquire(dir, 'folder'), /carol on other-host/);
  remote.heartbeat();
  clock += 4 * 60 * 1000;
  assert.throws(() => bob.acquire(dir, 'folder'), /carol/);
  clock += 2 * 60 * 1000; // 6 minutes without a heartbeat
  bob.acquire(dir, 'folder');
  assert.deepEqual(remote.heartbeat().map(item => item.target), [dir], 'the old holder learns it lost the lock');
});

test('a release never removes another user\'s lock', () => {
  const dir = folder();
  const alice = studio('alice', { pid: 4242 });
  alice.acquire(dir, 'folder');
  const bob = studio('bob', { pid: 2000, isProcessAlive: (pid) => pid !== 4242 });
  bob.acquire(dir, 'folder');
  alice.release(dir);
  assert.match(fs.readFileSync(path.join(dir, FOLDER_LOCK), 'utf8'), /"user": "bob"/);
});

test('a folder the user cannot write to is refused with a clear message', { skip: process.platform === 'win32' || process.getuid?.() === 0 }, () => {
  const dir = folder();
  fs.chmodSync(dir, 0o555);
  try {
    assert.throws(() => studio('alice').acquire(dir, 'folder'), /could not lock .* can write to its folder/);
  } finally { fs.chmodSync(dir, 0o755); }
});
