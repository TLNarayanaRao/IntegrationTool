"""R11 concurrency: the idle JMS sender reaper must not fail a send in flight.

_send_jms_reused looks the cached sender up under the global lock, then waits
for the sender's own lock. When the idle reaper (every 30 s, senders idle for
60 s) took the sender lock in between, it marked the entry stopped and the
send raised "JMS sender was stopped": a message send failed although nobody
stopped anything. The reaper now marks the entry 'idle' and the send starts a
new sender."""
import threading
import time
import unittest
from unittest.mock import patch

from app import java_bridge


class _Process:
    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 0


class _Worker:
    started = 0

    def __init__(self):
        _Worker.started += 1
        self.process = _Process()
        self.closed = False

    def request(self, operation, values, timeout=None):
        return {'ok': True, 'sent': values.get('body')}

    def close(self):
        self.closed = True
        self.process.alive = False


class _ReaperFirstLock:
    """The sender lock, with the reaper winning the race on the next blocking acquire."""

    def __init__(self):
        self.lock = threading.Lock()
        self.race_once = True

    def acquire(self, blocking=True, timeout=-1):
        if blocking and self.race_once:
            self.race_once = False
            java_bridge._reap_idle_jms_senders()
        return self.lock.acquire(blocking, timeout)

    def release(self):
        self.lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


class JmsSenderReaperRaceTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(java_bridge, '_jms_reaper_started', True))
        self.enterContext(patch.dict(java_bridge._jms_senders, clear=True))
        self.enterContext(patch.object(java_bridge, '_start_jms_sender', side_effect=lambda config, values: _Worker()))
        self.enterContext(patch.object(java_bridge, '_track_process'))
        self.enterContext(patch.object(java_bridge, '_untrack_process'))
        _Worker.started = 0
        self.config = {'serverUrl': 'tcp://broker.invalid:61616', '_executionScope': 'r11'}

    def send(self, body):
        return java_bridge._send_jms_reused(self.config, {'destination': 'orders', 'body': body}, 5.0)

    def test_send_racing_the_idle_reaper_starts_a_new_sender(self):
        self.assertEqual(self.send('first')['sent'], 'first')
        (entry,) = java_bridge._jms_senders.values()
        entry['lastUsed'] = time.monotonic() - 120
        entry['lock'] = _ReaperFirstLock()
        old_worker = entry['worker']
        result = self.send('second')
        self.assertEqual(result['sent'], 'second')
        self.assertFalse(result['senderReused'])
        self.assertTrue(old_worker.closed)
        self.assertEqual(_Worker.started, 2)
        (fresh,) = java_bridge._jms_senders.values()
        self.assertIsNot(fresh, entry)
        self.assertFalse(fresh['stopped'])

    def test_explicit_stop_still_fails_the_send(self):
        self.send('first')
        ((key, entry),) = java_bridge._jms_senders.items()
        java_bridge.close_jms_senders('r11')
        self.assertIs(entry['stopped'], True)
        java_bridge._jms_senders[key] = entry  # a send that looked it up just before Debug Stop
        with self.assertRaisesRegex(java_bridge.JavaBridgeError, 'stopped'):
            self.send('second')


if __name__ == '__main__':
    unittest.main()
