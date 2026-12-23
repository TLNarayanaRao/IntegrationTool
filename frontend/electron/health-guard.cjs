// Watches the local runtime and restarts it when it freezes or crashes.
// It runs in the desktop shell because a frozen runtime cannot repair itself.
//
// A slow answer never causes a restart on its own: the runtime must fail
// `failures` checks in a row over at least `unresponsiveMs`. Counting checks as
// well as time keeps a computer that was asleep from looking frozen.
function createHealthGuard({
  probe, restart, onChange = () => {}, record = () => {},
  intervalMs = 5000, retryMs = 1000, failures = 5, unresponsiveMs = 25000,
  maxRestarts = 3, windowMs = 10 * 60 * 1000,
  now = Date.now, schedule = setTimeout, cancel = clearTimeout,
}) {
  let status = { state: 'ready', reason: '', at: 0, restarts: 0 };
  let timer;
  let started = false;
  let stopped = false;
  let failed = 0;
  let firstFailure = 0;
  let history = [];
  let recovery;

  const publish = (state, reason) => {
    status = { state, reason, at: now(), restarts: history.length };
    onChange(status);
  };
  const next = (delay) => {
    cancel(timer);
    if (!stopped) timer = schedule(tick, delay);
  };
  const healthy = () => { failed = 0; firstFailure = 0; };

  async function tick() {
    if (stopped || recovery) return;
    let ok = false;
    try { ok = await probe() === true; } catch { ok = false; }
    if (stopped || recovery) return;
    if (ok) {
      healthy();
      // The runtime answered again after Studio had given up on it.
      if (status.state === 'failed') publish('ready', '');
      next(intervalMs);
      return;
    }
    if (!failed) firstFailure = now();
    failed += 1;
    if (status.state !== 'failed' && failed >= failures && now() - firstFailure >= unresponsiveMs) void recover('unresponsive');
    else next(status.state === 'failed' ? intervalMs : retryMs);
  }

  function recover(reason) {
    if (stopped) return Promise.resolve(false);
    if (recovery) return recovery;
    cancel(timer);
    recovery = (async () => {
      while (!stopped) {
        history = history.filter((at) => now() - at < windowMs);
        if (history.length >= maxRestarts) {
          record(`Automatic recovery stopped after ${history.length} restarts (${reason}).`);
          publish('failed', reason);
          return false;
        }
        history.push(now());
        publish('recovering', reason);
        record(`Restarting the runtime (${reason}), attempt ${history.length} of ${maxRestarts}.`);
        try {
          await restart(reason);
          if (stopped) return false;
          healthy();
          record('The runtime is healthy again.');
          publish('recovered', reason);
          return true;
        } catch (error) {
          record(`The restart failed: ${error?.message || error}`);
        }
      }
      return false;
    })().finally(() => {
      recovery = undefined;
      next(intervalMs);
    });
    return recovery;
  }

  return {
    start() { if (!started && !stopped) { started = true; next(intervalMs); } },
    stop() { stopped = true; cancel(timer); },
    status: () => status,
    /** The runtime process ended without Studio asking it to. */
    crashed: () => (started ? recover('crashed') : Promise.resolve(false)),
    /** The user asked for a restart: earlier automatic attempts no longer count. */
    restartNow() {
      if (recovery || !started) return recovery || Promise.resolve(false);
      history = [];
      return recover('requested');
    },
  };
}

/** Allows at most `limit` reloads of a crashed Studio page per window. */
function createReloadLimit(limit = 2, windowMs = 10 * 60 * 1000, now = Date.now) {
  let history = [];
  return () => {
    history = history.filter((at) => now() - at < windowMs);
    if (history.length >= limit) return false;
    history.push(now());
    return true;
  };
}

module.exports = { createHealthGuard, createReloadLimit };
