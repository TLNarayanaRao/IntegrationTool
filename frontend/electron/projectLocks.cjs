'use strict';
// Cross-user project locks for project folders and project files that live in
// a shared location (a shared drive, C:\Projects on a shared machine, a network
// share). The lock is a small file beside the project, so it works for every
// Studio on every machine that can see the folder:
//   <folder>/.mina-project.lock      for a project folder
//   <file>.mina-lock                 for a project file (.mpackage, .json, ...)
// The holder rewrites its heartbeat every minute. Another user's lock is honoured
// until its Studio is gone: on the same machine its process has exited, anywhere
// else its heartbeat is older than the stale limit.
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const FOLDER_LOCK = '.mina-project.lock';
const FILE_LOCK_SUFFIX = '.mina-lock';

class ProjectLockedError extends Error {
  constructor(message, owner) {
    super(message);
    this.name = 'ProjectLockedError';
    this.code = 'MINA_PROJECT_LOCKED';
    this.owner = owner;
  }
}

const defaultUser = () => {
  try { return os.userInfo().username; } catch { return process.env.USERNAME || process.env.USER || 'unknown'; }
};

const defaultProcessAlive = (pid) => {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try { process.kill(pid, 0); return true; } catch (error) { return error.code === 'EPERM'; }
};

function lockPathFor(target, kind) {
  return kind === 'folder' ? path.join(target, FOLDER_LOCK) : `${target}${FILE_LOCK_SUFFIX}`;
}

function describeOwner(owner) {
  const who = owner && owner.user ? owner.user : 'another user';
  const where = owner && owner.host ? ` on ${owner.host}` : '';
  const since = owner && owner.openedAt ? ` since ${new Date(owner.openedAt).toLocaleString()}` : '';
  return `${who}${where}${since}`;
}

function createProjectLocks(options = {}) {
  const user = options.user || defaultUser();
  const host = options.host || os.hostname();
  const pid = options.pid || process.pid;
  const now = options.now || (() => Date.now());
  const staleMs = options.staleMs || 5 * 60 * 1000;
  const isProcessAlive = options.isProcessAlive || defaultProcessAlive;
  const held = new Map(); // normalized target -> { lockPath, token, target, kind }
  const keyOf = (target) => {
    const resolved = path.resolve(target);
    return process.platform === 'win32' ? resolved.toLowerCase() : resolved;
  };
  const sameIdentity = (owner) => owner && String(owner.user || '').toLowerCase() === String(user).toLowerCase()
    && String(owner.host || '').toLowerCase() === String(host).toLowerCase();

  const readOwner = (lockPath) => {
    try { return JSON.parse(fs.readFileSync(lockPath, 'utf8')); } catch (error) {
      if (error.code === 'ENOENT') return null;
      return { unreadable: true }; // half-written or foreign file: treat as held until stale by mtime
    }
  };
  const lockAge = (lockPath, owner) => {
    const beat = owner && Date.parse(owner.heartbeatAt || owner.openedAt || '');
    if (Number.isFinite(beat)) return now() - beat;
    try { return now() - fs.statSync(lockPath).mtimeMs; } catch { return Infinity; }
  };
  const isStale = (lockPath, owner) => {
    if (!owner || owner.unreadable) return lockAge(lockPath, owner) > staleMs;
    const local = String(owner.host || '').toLowerCase() === String(host).toLowerCase();
    if (local && !isProcessAlive(Number(owner.pid))) return true;
    return lockAge(lockPath, owner) > staleMs;
  };
  const record = (token, openedAt) => JSON.stringify({
    product: 'MINA Studio', user, host, pid, token, openedAt, heartbeatAt: new Date(now()).toISOString(),
  }, null, 2);
  const replaceAtomically = (lockPath, text) => {
    const temporary = `${lockPath}.${crypto.randomUUID()}.tmp`;
    fs.writeFileSync(temporary, text, { encoding: 'utf8', flag: 'wx' });
    try { fs.renameSync(temporary, lockPath); } catch (error) { fs.rmSync(temporary, { force: true }); throw error; }
  };
  const permissionError = (target, error) => new Error(
    `Studio could not lock ${target} for you (${error.code || error.message}). ` +
    'A shared project can only be opened by a user who can write to its folder, so no one else can open it at the same time.');

  function acquire(target, kind = 'folder') {
    if (typeof target !== 'string' || !target) throw new Error('No project location to lock.');
    const key = keyOf(target);
    const lockPath = lockPathFor(target, kind);
    const existing = held.get(key);
    if (existing) {
      const owner = readOwner(lockPath);
      if (owner && owner.token === existing.token) return { lockPath, owner, alreadyHeld: true };
      held.delete(key); // lost it (removed by hand or taken over after a long sleep); try again
    }
    const token = crypto.randomUUID();
    const openedAt = new Date(now()).toISOString();
    try {
      fs.writeFileSync(lockPath, record(token, openedAt), { encoding: 'utf8', flag: 'wx' });
    } catch (error) {
      if (error.code !== 'EEXIST') throw permissionError(target, error);
      const owner = readOwner(lockPath);
      if (!sameIdentity(owner) && !isStale(lockPath, owner)) {
        throw new ProjectLockedError(
          `${path.basename(target)} is already open in MINA Studio by ${describeOwner(owner)}. ` +
          'Ask them to close it first. Only one user can have a shared project open at a time.', owner);
      }
      // Our own earlier lock (Studio crashed or was killed) or an abandoned one.
      try { replaceAtomically(lockPath, record(token, openedAt)); } catch (replaceError) { throw permissionError(target, replaceError); }
      const confirmed = readOwner(lockPath);
      if (!confirmed || confirmed.token !== token) {
        throw new ProjectLockedError(`${path.basename(target)} was just opened by ${describeOwner(confirmed)}.`, confirmed);
      }
    }
    held.set(key, { lockPath, token, target, kind, openedAt });
    return { lockPath, owner: readOwner(lockPath), alreadyHeld: false };
  }

  function release(target) {
    if (typeof target !== 'string' || !target) return false;
    const key = keyOf(target);
    const entry = held.get(key);
    if (!entry) return false;
    held.delete(key);
    const owner = readOwner(entry.lockPath);
    if (owner && owner.token === entry.token) {
      try { fs.rmSync(entry.lockPath, { force: true }); } catch { /* best effort; it goes stale on its own */ }
    }
    return true;
  }

  function releaseAll() { for (const entry of [...held.values()]) release(entry.target); }

  function heartbeat() {
    const lost = [];
    for (const [key, entry] of [...held.entries()]) {
      const owner = readOwner(entry.lockPath);
      if (!owner || owner.token !== entry.token) { held.delete(key); lost.push({ target: entry.target, openedBy: owner ? describeOwner(owner) : 'another user' }); continue; }
      try { replaceAtomically(entry.lockPath, record(entry.token, entry.openedAt)); } catch { /* retried next beat */ }
    }
    return lost;
  }

  function isHeld(target) { return typeof target === 'string' && held.has(keyOf(target)); }

  return { acquire, release, releaseAll, heartbeat, isHeld, held: () => [...held.values()].map((entry) => entry.target) };
}

module.exports = { createProjectLocks, ProjectLockedError, lockPathFor, FOLDER_LOCK, FILE_LOCK_SUFFIX };
