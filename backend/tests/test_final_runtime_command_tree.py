"""External Command timeout must stop the whole process tree, not only the direct child.

On Windows, killing a launcher (cmd.exe, powershell.exe, a script host) left its
child processes running after the activity had already failed with a timeout.
"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from app.faults import MinaFault
from app.models import Activity
from app.runtime import WorkflowRuntime

SCRIPT = '''import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(2); open(sys.argv[1], 'w').write('late')", sys.argv[1]])
time.sleep(30)
'''


class CommandTreeTimeoutTests(unittest.TestCase):
    def test_timeout_stops_grandchildren(self):
        with tempfile.TemporaryDirectory() as folder:
            script, marker = Path(folder) / 'launcher.py', Path(folder) / 'marker.txt'
            script.write_text(SCRIPT, encoding='utf-8')
            activity = Activity(id='cmd', type='basic', name='Command', config={
                'operation': 'external_command', 'command': f'"{sys.executable}" "{script}" "{marker}"', 'timeoutSeconds': 1})
            started = time.monotonic()
            with self.assertRaises(MinaFault) as caught:
                asyncio.run(WorkflowRuntime().execute(activity, dict(input={}, last={}, context={}, properties={}, vars={})))
            self.assertEqual(caught.exception.fault_type, 'CommandExecutionError')
            self.assertLess(time.monotonic() - started, 10)
            time.sleep(3)
            self.assertFalse(marker.exists(), 'a child of the timed-out command kept running')


if __name__ == '__main__':
    unittest.main()
