"""Messages and log text are not double-encoded (final review round 11).

``app/main.py`` held "Â·" (UTF-8 "·" decoded as Windows-1252 and saved again)
in the listener subscription label written to the deployment worker log and
the Studio endpoint list, and in the "Start input validation failed" error.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# UTF-8 punctuation and accented letters read as Windows-1252, then saved as UTF-8.
MOJIBAKE = re.compile('\u00c2[\u00a0-\u00bf]|\u00e2\u20ac|\u00c3[\u0080-\u00bf]')
SOURCES = ('backend/app', 'backend/run_deployment.py', 'backend/run_sidecar.py', 'administrator/app',
           'administrator/agent', 'scripts/linux', 'frontend/electron')


class NoMojibake(unittest.TestCase):
    def test_runtime_and_control_plane_sources_have_no_double_encoded_text(self):
        found = []
        for name in SOURCES:
            root = ROOT / name
            files = [root] if root.is_file() else [path for path in root.rglob('*')
                                                   if path.suffix in ('.py', '.cjs', '.js') and '__pycache__' not in path.parts]
            for path in files:
                text = path.read_text(encoding='utf-8', errors='ignore')
                for number, line in enumerate(text.splitlines(), 1):
                    if MOJIBAKE.search(line):
                        found.append(f'{path.relative_to(ROOT)}:{number}')
        self.assertEqual(found, [])

    def test_subscription_label_uses_a_middle_dot(self):
        from app.main import _event_subscription
        from app.models import Activity, Project, TaskDefinition
        timer = Activity(id='t', type='timer', name='Timer', config={})
        task = TaskDefinition(id='task', name='Task', kind='starter', activities=[timer], transitions=[])
        project = Project(id='p', name='P', tasks=[task], active_environment='local')
        self.assertEqual(_event_subscription(project, task, timer, 'local')['url'],
                         'TIMER \u00b7 configured schedule')  # a Scheduler has no connection
        queue = Activity(id='q', type='ems', name='Queue', config={'queue': 'orders'})
        self.assertEqual(_event_subscription(project, task, queue, 'local')['url'], 'EMS \u00b7 unconfigured connection \u00b7 orders')


if __name__ == '__main__':
    unittest.main()
