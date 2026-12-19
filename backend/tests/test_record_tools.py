import json
import re
import unittest
from pathlib import Path

from app.faults import MinaFault
from app.record_tools import execute, preview


class RecordToolsTests(unittest.TestCase):
    def test_examples_in_preview_run_debug_and_engine(self):
        from backend.tests import test_python_mapper_parity as parity
        check = parity.PythonMapperParityTests()
        samples = (Path(__file__).resolve().parents[2] / 'frontend/src/toolSamples.ts').read_text('utf8')
        for tool, op, fields, expected in [
            ('record-join', 'join_records', ('records', 'referenceRows'), {
                'matchedCount': 1, 'unmatchedCount': 1, 'joined': [
                    {'record': {'customer': {'id': 1}}, 'match': {'id': 1, 'tier': 'Gold'}},
                    {'record': {'customer': {'id': 2}}, 'match': None}]}),
            ('record-diff', 'compare_records', ('previousRows', 'currentRows'), {
                'inserted': [{'id': 3}], 'updated': [{'before': {'id': 1, 'qty': 3}, 'after': {'id': 1, 'qty': 5}}],
                'deleted': [{'id': 2}], 'unchangedCount': 1})
        ]:
            with self.subTest(operation=op):
                source = re.search(r'tool: "' + tool + r'".*?input: \'([^\']+)\'', samples, re.S)[1]
                self.assertEqual(json.loads(preview({'operation': op, 'input': source})['output']), expected)
                cfg = json.loads(source)
                payload = {key: cfg.pop(key) for key in fields}
                cfg.update(operation=op, inputMappings={key: '${input.' + key + '}' for key in fields})
                project = check.project(input_mappings={'result': '${last}'})
                task = project['tasks'][0]
                task['activities'].insert(1, dict(id='Process', name='Process', type='basic', config=cfg))
                task['transitions'] = [dict(id='t0', source='Start', target='Process'),
                                       dict(id='t1', source='Process', target='End')]
                check.assert_studio(project, payload, expected)
                check.assert_exports(project, payload, expected, test_zip=True)

    def test_inner_preserves_order_and_distinguishes_strings(self):
        cfg = dict(records=[{'id': '1'}, {'id': 1}, {'id': 1}], referenceRows=[{'id': 1}], joinMode='Inner')
        result = execute('join_records', cfg)
        self.assertEqual(result['joined'], [{'record': {'id': 1}, 'match': {'id': 1}}] * 2)
        self.assertEqual(result['unmatchedCount'], 1)
        self.assertEqual(execute('join_records', dict(records=[], referenceRows=[]))['joined'], [])

    def test_nested_comparison(self):
        rows = [{'id': 0, 'a': [True]}, {'id': 1, 'a': [2, 3]}, {'id': 2, 'a': {'x': 5}}]
        now = [{'id': 0, 'a': [1]}, {'id': 1, 'a': [3, 2]}, {'a': {'x': 5}, 'id': 2}]
        out = execute('compare_records', dict(previousRows=rows, currentRows=now))
        self.assertEqual([item['after'] for item in out['updated']], now[:2])
        self.assertEqual(out['unchangedCount'], 1)

    def test_invalid_keys_and_duplicates(self):
        for rows in [[{}], [{'id': True}], [{'id': ' '}], [{'id': 1}, {'id': 1}], 'invalid']:
            for op, cfg in [('compare_records', dict(previousRows=rows, currentRows=[])),
                            ('compare_records', dict(previousRows=[], currentRows=rows)),
                            ('join_records', dict(records=[], referenceRows=rows))]:
                with self.assertRaises(MinaFault) as exc:
                    execute(op, cfg)
                self.assertEqual(exc.exception.fault_type, 'InvalidInputException')

    def test_preview_limits_and_precision(self):
        with self.assertRaisesRegex(MinaFault, 'line 1'):
            preview(dict(operation='join_records', input='{'))
        data = dict(records=[{'id': 1}] * 30, referenceRows=[{'id': 1, 'value': 'x' * 40000}])
        with self.assertRaisesRegex(MinaFault, 'preview limit'):
            preview(dict(operation='join_records', input=json.dumps(data)))
        result = preview(dict(operation='compare_records', input='{"previousRows":[],"currentRows":[{"id":12345678901234567890}]}'))
        self.assertIn('12345678901234567890', result['output'])

