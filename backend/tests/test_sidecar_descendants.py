"""The desktop runtime ends its own child processes only."""
import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('sidecar_descendants', Path(__file__).resolve().parents[1] / 'run_sidecar.py')
sidecar = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sidecar)
WAIT = [sys.executable, '-c', 'import time; time.sleep(60)']


class Descendants(unittest.TestCase):
    def start(self, command):
        process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_children_and_grandchildren_end(self):
        parent = self.start([sys.executable, '-u', '-c', f"import subprocess, time; print(subprocess.Popen({WAIT!r}).pid); time.sleep(60)"])
        grandchild = int(parent.stdout.readline())
        killed = sidecar.kill_descendants()
        self.assertLessEqual({parent.pid, grandchild}, set(killed))
        self.assertNotEqual(parent.wait(10), None)

    @unittest.skipUnless(os.name == 'nt', 'Windows keeps the ID of an ended parent')
    def test_a_process_older_than_its_recorded_parent_is_left_alone(self):
        stranger = self.start(WAIT)
        runtime = self.start(WAIT)  # started later, as if it had received the ID of the parent of the other one
        with patch.object(sidecar, '_child_pids', return_value={stranger.pid: runtime.pid}):
            self.assertEqual(sidecar.kill_descendants(runtime.pid), [])
        self.assertIsNone(stranger.poll())


if __name__ == '__main__':
    unittest.main()
