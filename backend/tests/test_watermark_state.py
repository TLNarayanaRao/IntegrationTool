import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from app.models import Project
from app.watermark_state import WatermarkStateError, execute


class WatermarkStateTests(unittest.TestCase):
    def test_namespace_isolation_and_conflict_preserve_current_value(self):
        with TemporaryDirectory() as folder:
            scope = {'watermarkStore': str(Path(folder) / 'state.sqlite3'),
                     'watermarkNamespace': 'orders/qa', 'watermarkKey': 'east'}
            self.assertEqual(execute('watermark_read', scope), {
                'found': False, 'version': 0, 'watermark': None, 'updatedAt': None,
            })
            saved = execute('watermark_save', {**scope, 'expectedVersion': 0, 'watermark': {'cursor': 'café'}})
            self.assertTrue(saved['saved'])
            self.assertEqual(saved['version'], 1)
            self.assertTrue(saved['updatedAt'].endswith('+00:00'))
            conflict = execute('watermark_save', {**scope, 'expectedVersion': 0, 'watermark': 'stale'})
            self.assertEqual(conflict, {**saved, 'saved': False})
            for isolated in ({**scope, 'watermarkKey': 'west'}, {**scope, 'watermarkNamespace': 'orders/dev'}):
                self.assertFalse(execute('watermark_read', isolated)['found'])
            for value in (None, '', True, 1.5, -1):
                with self.assertRaises(WatermarkStateError):
                    execute('watermark_save', {**scope, 'expectedVersion': value, 'watermark': 'new'})
            with self.assertRaisesRegex(WatermarkStateError, '16 KiB'):
                execute('watermark_save', {**scope, 'expectedVersion': 1, 'watermark': 'é' * 10000})
            with self.assertRaisesRegex(WatermarkStateError, 'persistent file path'):
                execute('watermark_read', {**scope, 'watermarkStore': ':memory:'})
            with self.assertRaisesRegex(WatermarkStateError, 'persistent file path'):
                execute('watermark_read', {**scope, 'watermarkStore': False})
            with self.assertRaisesRegex(WatermarkStateError, 'object keys must be strings'):
                execute('watermark_save', {**scope, 'expectedVersion': 1, 'watermark': {1: 'numeric', '1': 'string'}})
            with self.assertRaisesRegex(WatermarkStateError, 'valid JSON value'):
                execute('watermark_save', {**scope, 'expectedVersion': 1, 'watermark': {'cursor': (1, 2)}})
            self.assertEqual(execute('watermark_read', scope)['watermark'], {'cursor': 'café'})

    def test_corrupt_stored_watermark_is_reported_as_a_typed_fault(self):
        with TemporaryDirectory() as folder:
            scope = {'watermarkStore': str(Path(folder) / 'corrupt.sqlite3'),
                     'watermarkNamespace': 'orders', 'watermarkKey': 'east'}
            execute('watermark_save', {**scope, 'expectedVersion': 0, 'watermark': 1})
            with closing(sqlite3.connect(scope['watermarkStore'])) as db:
                for version, value in ((1, 'NaN'), (1, '1e9999'), (1, 'null'), (1, '{"key":1,"key":2}'), ('broken', '1')):
                    with self.subTest(version=version, value=value):
                        db.execute('UPDATE watermarks SET version=?, value=?', (version, value))
                        db.commit()
                        with self.assertRaisesRegex(WatermarkStateError, 'corrupt'):
                            execute('watermark_read', scope)

    def test_concurrent_creates_and_updates_allow_one_winner(self):
        with TemporaryDirectory() as folder:
            scope = {'watermarkStore': str(Path(folder) / 'race.sqlite3'),
                     'watermarkNamespace': 'feeds', 'watermarkKey': 'orders'}
            with ThreadPoolExecutor(max_workers=12) as workers:
                for expected in (0, 1):
                    def save(index):
                        return execute('watermark_save', {**scope, 'expectedVersion': expected, 'watermark': index})

                    attempts = list(workers.map(save, range(12)))
                    winners = [result for result in attempts if result['saved']]
                    self.assertEqual(len(winners), 1)
                    self.assertTrue(all(item['version'] == expected + 1 for item in attempts))
                    current = execute('watermark_read', scope)
                    self.assertEqual(current, {key: value for key, value in winners[0].items() if key != 'saved'})

    def test_versioned_flow_in_run_debug_and_both_archives(self):
        script = Path(__file__).parents[2] / 'scripts' / 'flow-throughput.py'
        spec = importlib.util.spec_from_file_location('watermark_flow_test', script)
        harness = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harness)

        settings = {'watermarkNamespace': 'incremental-orders', 'watermarkStore': '${input.store}'}

        def task(name, activities):
            nodes = [dict(id='Start', name='Start', type='start'), *activities, dict(id='End', name='End', type='end')]
            links = [dict(id=str(index), source=left['id'], target=right['id'])
                     for index, (left, right) in enumerate(zip(nodes, nodes[1:]))]
            return dict(id=name, name=name, kind='subtask', activities=nodes, transitions=links)

        def step(name, operation, mappings):
            return dict(id=name, name=name, type='basic', config={
                'operation': operation, **settings, 'inputMappings': {'watermarkKey': '${input.key}', **mappings},
            })

        read = step('Read-Watermark', 'watermark_read', {})
        project = Project.model_validate({'id': 'watermark-qa', 'name': 'Watermark QA', 'tasks': [
            task('Read', [read]),
            task('Read-And-Save', [read, step('Save-Watermark', 'watermark_save', {
                'expectedVersion': '${Read-Watermark.version}', 'watermark': '${input.cursor}',
            })]),
            task('Save', [step('Save-Watermark', 'watermark_save', {
                'expectedVersion': '${input.version}', 'watermark': '${input.cursor}',
            })]),
        ]})

        async def verify(folder):
            for mode in ('run', 'debug', 'python-direct', 'python-engine'):
                with self.subTest(mode=mode):
                    data = {'store': str(folder / f'{mode}.sqlite3'), 'key': 'orders'}
                    executor = harness.Executor(mode, project, str(folder / f'{mode}.log'))
                    try:
                        await executor.start()
                        self.assertFalse((await executor.execute('Read', data))['found'])
                        created = await executor.execute('Read-And-Save', {**data, 'cursor': {'page': 'first'}})
                        self.assertTrue(created['saved'])
                        self.assertEqual(created['version'], 1)
                        advanced = await executor.execute('Read-And-Save', {**data, 'cursor': {'page': 'second'}})
                        self.assertEqual((advanced['saved'], advanced['version']), (True, 2))
                        rejected = await executor.execute('Save', {**data, 'version': 1, 'cursor': 'stale'})
                        self.assertEqual((rejected['saved'], rejected['watermark']), (False, {'page': 'second'}))
                    finally:
                        await executor.close()
                    reopened = harness.Executor(mode, project, str(folder / f'{mode}-reopened.log'))
                    try:
                        await reopened.start()
                        current = await reopened.execute('Read', data)
                        self.assertEqual((current['found'], current['version'], current['watermark']),
                                         (True, 2, {'page': 'second'}))
                    finally:
                        await reopened.close()

        with TemporaryDirectory() as directory:
            asyncio.run(verify(Path(directory)))

    def test_installed_sample_resumes_after_restart_and_handles_conflict_in_all_modes(self):
        root = Path(__file__).parents[2]
        spec = importlib.util.spec_from_file_location('watermark_sample_harness', root / 'scripts/flow-throughput.py')
        harness = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harness)
        sample = root / 'frontend/public/samples/incremental-watermark.json'
        project = Project.model_validate_json(sample.read_text(encoding='utf-8'))

        async def verify(folder):
            for mode in ('run', 'debug', 'python-direct', 'python-engine'):
                with self.subTest(mode=mode):
                    state = folder / mode
                    state.mkdir()
                    options = {'sampleDirectory': str(state)}
                    blocked_output = state / 'orders-from-0.json'
                    blocked_output.mkdir()
                    first = harness.Executor(mode, project, str(folder / f'{mode}-initial.log'))
                    try:
                        await first.start()
                        with self.assertRaisesRegex(RuntimeError, 'failed'):
                            await first.execute('Import-Next-Page', options)
                        self.assertFalse(execute('watermark_read', {
                            'watermarkStore': str(state / 'orders.sqlite3'),
                            'watermarkNamespace': 'sample.incremental-orders', 'watermarkKey': 'orders',
                        })['found'])
                        blocked_output.rmdir()
                        started = await first.execute('Import-Next-Page', options)
                        self.assertEqual((started['status'], started['previousOffset'], started['watermark'], started['version']),
                                         ('saved', 0, 2, 1))
                    finally:
                        await first.close()
                    resumed = harness.Executor(mode, project, str(folder / f'{mode}-restarted.log'))
                    try:
                        await resumed.start()
                        conflict = await resumed.execute('Import-Next-Page', {**options, 'simulateConflict': True})
                        self.assertEqual((conflict['status'], conflict['previousOffset'], conflict['watermark'], conflict['version']),
                                         ('conflict', 2, 4, 2))
                        finished = await resumed.execute('Import-Next-Page', options)
                        self.assertEqual((finished['status'], finished['previousOffset'], finished['watermark'], finished['version']),
                                         ('saved', 4, 5, 3))
                        no_changes = await resumed.execute('Import-Next-Page', options)
                        self.assertEqual((no_changes['status'], no_changes['writtenCount'], no_changes['version']),
                                         ('up-to-date', 0, 3))
                        self.assertEqual(sorted(path.name for path in state.glob('*.json')),
                                         ['orders-from-0.json', 'orders-from-2.json', 'orders-from-4.json'])
                        imported = [row['id'] for report in (started, conflict, finished)
                                    for row in json.loads(Path(report['outputFile']).read_text(encoding='utf-8'))]
                        self.assertEqual(imported, [1, 2, 3, 4, 5])
                    finally:
                        await resumed.close()

        with TemporaryDirectory() as directory:
            asyncio.run(verify(Path(directory)))
