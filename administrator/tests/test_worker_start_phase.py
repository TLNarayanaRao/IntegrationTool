"""An application counts as healthy once it has started, not when its process exists."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from administrator.app import deployment_health, log_files, main
from administrator.app.deployment_health import check_workers, prepare_worker_heartbeat, worker_phase


class WorkerStartPhase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / 'orders-1.log'
        self.marker = Path(prepare_worker_heartbeat(self.log)['MINA_WORKER_HEARTBEAT_FILE'])

    def health(self, alive=True):
        return check_workers([('orders-1', alive, self.log)])

    def launched(self, seconds_ago):
        moment = time.time() - seconds_ago
        os.utime(self.log.with_suffix('.launched'), (moment, moment))

    def test_pending_until_the_application_reports_ready(self):
        self.assertEqual((self.health()['status'], worker_phase(self.log)), ('PENDING', 'launching'))
        self.marker.write_text('starting')
        self.assertEqual(self.health()['status'], 'PENDING')
        self.assertIn('still starting on: orders-1', self.health()['message'])
        self.marker.write_text('ready')
        self.assertEqual((self.health()['status'], self.health()['source']), ('HEALTHY', 'runtime-heartbeat'))

    def test_a_worker_that_exits_or_hangs_while_starting_is_reported_as_such(self):
        self.assertEqual(self.health(alive=False)['status'], 'UNHEALTHY')
        self.marker.write_text('starting')
        os.utime(self.marker, (time.time() - 60,) * 2)
        self.assertEqual(self.health()['status'], 'UNRESPONSIVE')

    def test_older_archives_and_custom_commands_still_become_healthy(self):
        self.marker.touch()  # a heartbeat without a phase
        self.assertEqual(self.health()['status'], 'HEALTHY')
        self.marker.unlink()
        self.launched(deployment_health.LAUNCH_SECONDS + 1)  # no heartbeat at all
        self.assertEqual((self.health()['status'], self.health()['source']), ('HEALTHY', 'process'))
        self.log.with_suffix('.launched').unlink()  # started by an earlier Control Plane version
        self.assertEqual(self.health()['status'], 'HEALTHY')

    def test_one_starting_instance_keeps_the_deployment_pending(self):
        second = self.log.with_name('orders-2.log')
        prepare_worker_heartbeat(second)
        self.marker.write_text('ready')
        result = check_workers([('orders-1', True, self.log), ('orders-2', True, second)])
        self.assertEqual((result['status'], [row['status'] for row in result['checks']]), ('PENDING', ['HEALTHY', 'PENDING']))

    def test_the_marker_is_removed_with_the_other_instance_files(self):
        names = {path.name for path in log_files.instance_files(self.log.parent, 'orders')}
        self.assertIn('orders-1.launched', names)

    def test_a_rolling_update_waits_for_the_open_listener(self):
        instance = {'id': 'orders-1', 'log': str(self.log)}
        self.marker.write_text('starting')
        def ready():
            part = self.marker.with_suffix('.part'); part.write_text('ready'); os.replace(part, self.marker)
        timer = threading.Timer(.7, ready); timer.start(); self.addCleanup(timer.join)
        with patch.object(main, 'instance_running', return_value=True):
            begun = time.monotonic()
            main.wait_for_replacement({}, instance)
            self.assertGreaterEqual(time.monotonic() - begun, .6)
            self.marker.write_text('starting')
            with patch.object(main, 'REPLACEMENT_START_SECONDS', .4), self.assertRaisesRegex(RuntimeError, 'did not finish starting'):
                main.wait_for_replacement({}, instance)


if __name__ == '__main__':
    unittest.main()
