import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / 'audit-python-release.py'
spec = importlib.util.spec_from_file_location('release_audit', script)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class ReleaseAuditTests(unittest.TestCase):
    def invoke(self, components, reply):
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'payload.json'
            source.write_text(json.dumps({'bomFormat': 'CycloneDX', 'components': components}))
            with patch.object(sys, 'argv', [str(script), str(source)]), patch.object(
                    subprocess, 'run', side_effect=reply):
                return audit.main()

    def test_multiple_versions_are_checked_and_a_single_finding_fails_release(self):
        seen = []

        def lookup(command, **kwargs):
            name, version = Path(command[-1]).read_text().strip().split('==')
            seen.append((name, version))
            findings = [{'id': 'SYNTHETIC'}] if version == '1' else []
            body = {'dependencies': [{'name': name, 'version': version, 'vulns': findings}]}
            return subprocess.CompletedProcess(command, int(bool(findings)), json.dumps(body))

        rows = [{'name': 'Test_pkg', 'version': version, 'purl': 'pkg:pypi/test-pkg@' + version}
                for version in ('1', '2', '2')]
        self.assertEqual(self.invoke(rows, lookup), 1)
        self.assertEqual(seen, [('test-pkg', '1'), ('test-pkg', '2')])

    def test_empty_and_incomplete_inventories_are_rejected(self):
        with self.assertRaises(ValueError):
            self.invoke([], AssertionError('unexpected network call'))
        package = {'name': 'test', 'version': '1', 'purl': 'pkg:pypi/test@1'}
        for rows in ([], [{'name': 'test', 'skip_reason': 'unavailable'}]):
            with self.assertRaises(RuntimeError):
                self.invoke([package], lambda *a, **kw: subprocess.CompletedProcess(
                    [], 0, json.dumps({'dependencies': rows})))
