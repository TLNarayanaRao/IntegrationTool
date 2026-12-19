"""Exercise the installed reconciliation sample in Studio and packaged Python."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from app.models import Project
from backend.tests import test_python_mapper_parity as parity


class RecordSampleTests(unittest.TestCase):
    def setUp(self):
        samples = Path(__file__).resolve().parents[2] / 'frontend/public/samples'
        catalog = json.loads((samples / 'catalog.json').read_text(encoding='utf8'))
        card = next(item for item in catalog if item['id'] == 'join-compare-orders')
        self.assertTrue(card['ready'])
        self.project = json.loads((samples.parent / card['file'].lstrip('/')).read_text(encoding='utf8'))

    def test_default_and_empty(self):
        check = parity.PythonMapperParityTests()
        def order(key, customer, qty, tier):
            return {'record': {'id': key, 'customer': customer, 'qty': qty},
                    'match': {'id': customer, 'tier': tier} if tier else None}
        expected = dict(matched=2, unmatched=1, inserted=[order(104, 3, 5, None)],
                        deleted=[order(102, 2, 4, 'Silver')], unchanged=1,
                        updated=[dict(before=order(101, 1, 1, 'Gold'), after=order(101, 1, 3, 'Gold'))])
        check.assert_studio(self.project, {}, expected)
        check.assert_exports(self.project, {}, expected, test_zip=True)
        check.assert_studio(self.project, dict(previousOrders=[], currentOrders=[], customers=[]),
                            dict(matched=0, unmatched=0, inserted=[], deleted=[], updated=[], unchanged=0))

    def test_large_snapshots(self):
        n = 100000
        payload = dict(previousOrders=[dict(id=i, customer=i % 100) for i in range(n)],
                       currentOrders=[dict(id=i, customer=i % 100) for i in range(1, n + 1)],
                       customers=[dict(id=i) for i in range(1, 100)])
        payload['currentOrders'][0]['qty'] = 2
        expected = dict(matched=99000, unmatched=1000, unchanged=99998,
                        inserted=[dict(record=dict(id=n, customer=0), match=None)],
                        deleted=[dict(record=dict(id=0, customer=0), match=None)],
                        updated=[dict(before=dict(record=dict(id=1, customer=1), match=dict(id=1)),
                                      after=dict(record=dict(id=1, customer=1, qty=2), match=dict(id=1)))])
        parity.PythonMapperParityTests().assert_studio(self.project, payload, expected)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'orders.pympkg'
            from app.main import build_deployment_archive
            archive.write_bytes(build_deployment_archive(Project.model_validate(self.project),
                                'on-prem', ['local'], ['demo'], 'python-engine', None)[0])
            with zipfile.ZipFile(archive) as package:
                self.assertIn('application/engine/record_tools.py', package.namelist())
            source = Path(tmp) / 'order data.json'
            source.write_text(json.dumps(payload), encoding='utf-8-sig')
            cmd = [sys.executable, '-I', str(archive), '--task', 'main', '--input-file', str(source)]
            started = time.perf_counter()
            run = subprocess.run(cmd, cwd=tmp, text=True, capture_output=True, timeout=90)
            self.assertEqual(run.returncode, 0, run.stderr[-500:])
            self.assertEqual(json.loads(run.stdout), expected)
            print(f'Engine Python {n} rows per snapshot in {time.perf_counter()-started:.2f}s')
            conflict = subprocess.run(cmd + ['--input', '{}'], cwd=tmp, text=True, capture_output=True, timeout=30)
            self.assertEqual(conflict.returncode, 2)
            self.assertIn('--input-file', conflict.stderr)

