"""Emojis in a project and in its request, in Studio Run and in the exported Python engine."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.models import EnvironmentProperty, Project
from test_execution_parity_export import exported, write_files
from test_execution_parity_paths import act, chain, edge, run_path, starter
from test_r25_emoji_formats import SAMPLES

MIX = ' '.join(SAMPLES.values())
ROSE = '\U0001F339'


def emoji_project(folder):
    path = (Path(folder) / f'orders {ROSE}\u00e9.txt').as_posix()
    named = lambda activity, name: activity.model_copy(update={'name': name})
    task = starter('main', [
        act('start', 'start'),
        named(act('log', 'log', inputMappings={'message': f'concat("{ROSE} ", ${{input.text}})'}), f'Log {ROSE}'),
        named(act('write', 'file', operation='write', path=path, content='${input.text}', inputMappings={'path': path, 'content': '${input.text}'}), 'Write'),
        named(act('read', 'file', operation='read', path=path, inputMappings={'path': path}), f'Read {ROSE}'),
        act('end', 'end', inputMappings={'text': '${input.text}', 'constant': json.dumps(MIX, ensure_ascii=False), 'property': '${properties.app.greeting}',
                                         'field': '${input.' + ROSE + '}', 'file': '${activities.read.output}'}),
        act('other', 'end', inputMappings={'wrong': '"no rose"'})],
        [*chain('start'), edge('start', 'log', 'success_condition', '${input.' + ROSE + '} = "' + ROSE + '"'),
         edge('start', 'other', 'success_no_match'), *chain('log', 'write', 'read', 'end')])
    return Project(id='emoji', name=f'Orders {ROSE}', tasks=[task], active_environment='dev',
                   properties={'dev': [EnvironmentProperty(key='app.greeting', value=MIX)]})


class EmojiExportTests(unittest.TestCase):
    def check(self, output):
        self.assertEqual(MIX, output['text'])
        self.assertEqual(MIX, output['constant'])
        self.assertEqual(MIX, output['property'])
        self.assertEqual(ROSE, output['field'])
        self.assertIn(json.dumps(MIX, ensure_ascii=False)[1:-1], json.dumps(output['file'], ensure_ascii=False))

    def test_studio_and_the_exported_app_keep_every_emoji(self):
        payload = {'text': MIX, ROSE: ROSE}
        with tempfile.TemporaryDirectory() as folder:
            project = emoji_project(folder)
            studio = asyncio.run(run_path(project, 'main', payload))
            self.check(studio['output'])
            environment = {key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'MINA_'))}
            app = Path(folder, 'app')
            write_files(app, exported(project))
            for encoding in ('', 'cp1252', 'ascii', 'utf-8'):  # What the console or service manager uses.
                with self.subTest(console=encoding or 'default'):
                    for written in Path(folder).glob('orders*'): written.unlink()
                    extra = {'PYTHONIOENCODING': encoding} if encoding else {}
                    flags = [] if encoding else ['-E']
                    completed = subprocess.run([sys.executable, *flags, 'run.py', '--task', 'main', '--input', json.dumps(payload, ensure_ascii=False)],
                                               cwd=app, capture_output=True, timeout=120, env={**environment, **extra})
                    self.assertEqual(0, completed.returncode, completed.stderr[-1500:])
                    last = completed.stdout.strip().splitlines()[-1]
                    self.check(json.loads(last.decode('utf-8')))


if __name__ == '__main__':
    unittest.main()
