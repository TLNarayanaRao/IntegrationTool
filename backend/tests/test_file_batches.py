import asyncio
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from app.file_batches import FileBatchReadError, read_file_batch
from app.file_operations import file_activity
from app.models import Project


class FileBatchTests(unittest.TestCase):
    def test_empty_exact_and_repeated_eof(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'lines.txt'
            path.write_bytes(b'alpha\r\nbeta\n')
            cursors = {}
            config = {'path': str(path), 'batchSize': 1}
            first = read_file_batch('read_batch_text', config, cursors, 'batch')
            self.assertEqual((first['records'], first['startRecord'], first['endOfFile']), (['alpha'], 0, False))
            self.assertIsNone(cursors['batch'].source.stream)
            final = read_file_batch('read_batch_text', config, cursors, 'batch')
            self.assertEqual((final['records'], final['startRecord'], final['endOfFile']), (['beta'], 1, True))
            self.assertEqual(read_file_batch('read_batch_text', config, cursors, 'batch')['records'], [])
            self.assertEqual(read_file_batch('read_batch_text', {**config, 'restartReader': True}, cursors, 'batch'), first)
            path.write_bytes(b'')
            empty = read_file_batch('read_batch_text', config, {}, 'batch')
            self.assertEqual((empty['records'], empty['endOfFile']), ([], True))

    def test_readers_preserve_delimiters_json_types_and_xml_namespaces(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'payload'
            path.write_bytes('id,name\r\n1,"café,\r\nline"\r\n2,b\n'.encode())
            result = read_file_batch('read_batch_delimited', {'path': str(path), 'hasHeader': True}, {}, 'batch')
            self.assertEqual(result['records'], [{'id': '1', 'name': 'café,\r\nline'}, {'id': '2', 'name': 'b'}])
            # Cross the parser's I/O boundary inside an escaped string.
            values = ['x' * 65530 + '\\"☃', {'id': 9007199254740993}, None, [3, True]]
            path.write_text(json.dumps(values, ensure_ascii=False), encoding='utf-8')
            result = read_file_batch('read_batch_json', {'path': str(path)}, {}, 'batch')
            self.assertEqual(result['records'], values)
            path.write_text('{"id":1}\n\ntrue\r\n', encoding='utf-8')
            result = read_file_batch('read_batch_json', {'path': str(path), 'jsonLayout': 'JSON Lines'}, {}, 'batch')
            self.assertEqual(result['records'], [{'id': 1}, True])
            path.write_text('<outer xmlns:p="urn:part"><wrap><p:item p:id="7">Text <b/> tail</p:item>'
                            '<p:item>next</p:item></wrap></outer>', encoding='utf-8')
            config = {'path': str(path), 'recordElement': '{urn:part}item', 'batchSize': 1}
            cursors = {}
            first = read_file_batch('read_batch_xml', config, cursors, 'batch')
            item = ElementTree.fromstring(first['records'][0])
            self.assertEqual((item.tag, item.attrib, item.text, item[0].tail),
                             ('{urn:part}item', {'{urn:part}id': '7'}, 'Text ', ' tail'))
            self.assertTrue(read_file_batch('read_batch_xml', config, cursors, 'batch')['endOfFile'])

    def test_bounds_mutation_and_malformed_input(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'records'
            path.write_bytes(b'1234\n5678\n')
            config = {'path': str(path), 'maxBatchBytes': 6}
            cursors = {}
            first = read_file_batch('read_batch_text', config, cursors, 'batch')
            self.assertEqual((first['count'], first['endOfFile']), (1, False))
            path.write_bytes(b'replaced\n')
            with self.assertRaisesRegex(FileBatchReadError, 'changed between batches'):
                read_file_batch('read_batch_text', config, cursors, 'batch')
            self.assertIsNone(cursors['batch'].source.stream)
            with self.assertRaisesRegex(ValueError, 'failed in this task'):
                read_file_batch('read_batch_text', config, cursors, 'batch')
            for operation, content, error in (
                ('read_batch_delimited', b'"incomplete', 'unexpected end of data'),
                ('read_batch_json', b'[1,]', 'Missing item'),
                ('read_batch_json', b'[1] junk', 'Unexpected content'),
                ('read_batch_xml', b'<!DOCTYPE root><root/>', 'DOCTYPE'),
                ('read_batch_text', b'payload-too-long', 'maximum bytes'),
            ):
                with self.subTest(operation=operation, content=content):
                    path.write_bytes(content)
                    limit = {'maxRecordBytes': 8} if operation == 'read_batch_text' else {}
                    with self.assertRaisesRegex(FileBatchReadError, error):
                        read_file_batch(operation, {'path': str(path), **limit}, {}, 'batch')

    def test_path_parts_is_lexical_and_cross_platform(self):
        windows = file_activity('path_parts', {'path': r'\\server\share\archive\orders.tar.gz'}, None)
        self.assertEqual((windows['drive'], windows['stem'], windows['extension'], windows['absolute']),
                         (r'\\server\share', 'orders.tar', 'gz', True))
        posix = file_activity('path_parts', {'path': '/export/.profile'}, None)
        self.assertEqual((posix['parent'], posix['stem'], posix['extension'], posix['pathStyle']),
                         ('/export', '.profile', '', 'POSIX'))

    def test_compare_file_content_reports_difference_beyond_first_chunk(self):
        with TemporaryDirectory() as directory:
            first, second = Path(directory) / 'one', Path(directory) / 'two'
            prefix = b'x' * 65537
            first.write_bytes(prefix + b'a')
            second.write_bytes(prefix + b'b')
            inputs = {'path': str(first), 'comparisonPath': str(second)}
            result = file_activity('compare_content', inputs, None)
            self.assertFalse(result['identical'])
            self.assertEqual(result['firstDifferenceOffset'], len(prefix))
            second.write_bytes(prefix)
            self.assertEqual(file_activity('compare_content', inputs, None)['firstDifferenceOffset'], len(prefix))
            second.write_bytes(first.read_bytes())
            result = file_activity('compare_content', inputs, None)
            self.assertTrue(result['identical'])
            self.assertNotIn('firstDifferenceOffset', result)

    def test_file_batch_repeat_group_in_run_debug_and_both_archives(self):
        harness = Path(__file__).parents[2] / 'scripts' / 'flow-throughput.py'
        spec = importlib.util.spec_from_file_location('batch_flow_test', harness)
        flows = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(flows)

        def task(operation, settings):
            activities = [
                dict(id='Start', name='Start', type='start'),
                dict(id='Batch', name='Batch', type='file', config={'operation': operation, **settings,
                     'inputMappings': {'path': '${input.path}', 'batchSize': 2}}),
                dict(id='Write', name='Write', type='file', config={'operation': 'write', 'append': True,
                     'addLineSeparator': True, 'inputMappings': {'path': '${input.target}', 'textContent': '${Batch.records}'}}),
                dict(id='End', name='End', type='end', config={'inputMappings': {
                    'endOfFile': '${Batch.endOfFile}', 'lastStart': '${Batch.startRecord}'}}),
            ]
            transitions = [dict(id=str(index), source=source['id'], target=target['id'])
                           for index, (source, target) in enumerate(zip(activities, activities[1:]))]
            return dict(id=operation, name=operation, kind='subtask', activities=activities, transitions=transitions,
                        groups=[dict(id='Repeat', name='Read until EOF', type='repeat', member_activity_ids=['Batch', 'Write'],
                                     config={'condition': '${Batch.endOfFile} = true()', 'maxIterations': 5})])

        async def verify(folder):
            cases = [
                ('read_batch_text', {}, b'a\nb\nc\n', ['a', 'b', 'c']),
                ('read_batch_delimited', {'hasHeader': True}, b'id,value\n1,a\n2,b\n3,c\n',
                 [{'id': str(index), 'value': value} for index, value in enumerate('abc', 1)]),
                ('read_batch_xml', {}, b'<root><r>a</r><r>b</r><r>c</r></root>', [f'<r>{value}</r>' for value in 'abc']),
                ('read_batch_json', {}, b'[1,2,3]', [1, 2, 3]),
            ]
            def utility(operation, inputs):
                return {'id': operation, 'name': operation, 'kind': 'subtask', 'activities': [
                {'id': 'Start', 'name': 'Start', 'type': 'start'},
                {'id': 'Utility', 'name': 'Utility', 'type': 'file', 'config': {
                    'operation': operation, 'inputMappings': inputs}},
                {'id': 'End', 'name': 'End', 'type': 'end'}],
                'transitions': [{'id': '1', 'source': 'Start', 'target': 'Utility'}, {'id': '2', 'source': 'Utility', 'target': 'End'}]}
            utilities = [utility('path_parts', {'path': '${input.path}'}),
                         utility('compare_content', {'path': '${input.path}', 'comparisonPath': '${input.comparison}'})]
            project = Project.model_validate({'id': 'batch-qa', 'name': 'Batch QA',
                                              'tasks': [task(kind, settings) for kind, settings, *_ in cases] + utilities})
            for mode in ('run', 'debug', 'python-direct', 'python-engine'):
                executor = flows.Executor(mode, project, str(folder / (mode + '.log')))
                try:
                    await executor.start()
                    for operation, _, content, expected in cases:
                        with self.subTest(mode=mode, operation=operation):
                            path = folder / (operation + '.input')
                            target = folder / (mode + operation + '.result')
                            path.write_bytes(content)
                            result = await executor.execute(operation, {'path': str(path), 'target': str(target)})
                            self.assertEqual(result, {'endOfFile': True, 'lastStart': 2})
                            text = target.read_text(encoding='utf-8')
                            decoder = json.JSONDecoder()
                            first, index = decoder.raw_decode(text)
                            final, stop = decoder.raw_decode(text[index:].lstrip())
                            self.assertEqual(first + final, expected)
                            self.assertEqual((len(first), len(final)), (2, 1))
                            self.assertFalse(text[index:].lstrip()[stop:].strip())
                    parts = await executor.execute('path_parts', {'path': '/drop/order.csv'})
                    self.assertEqual((parts['parent'], parts['name'], parts['extension']), ('/drop', 'order.csv', 'csv'))
                    comparison = path.with_suffix('.other')
                    comparison.write_bytes(b'[1,3,3]')
                    files = {'path': str(path), 'comparison': str(comparison)}
                    result = await executor.execute('compare_content', files)
                    self.assertEqual((result['identical'], result['firstDifferenceOffset']), (False, 3))
                    comparison.write_bytes(path.read_bytes())
                    self.assertTrue((await executor.execute('compare_content', files))['identical'])
                finally:
                    await executor.close()

        with TemporaryDirectory() as directory:
            asyncio.run(verify(Path(directory)))
