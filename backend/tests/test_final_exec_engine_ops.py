"""Exported engine production hooks: intake controls applied live."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from app.raw_python_support import runtime_ops
from app.raw_python_support.runtime_ops import RuntimeOps


class LiveControlFile(unittest.TestCase):
    def test_a_replaced_control_file_is_reread_even_when_its_mtime_is_unchanged(self):
        # Coarse file-system timestamps (FAT, SMB shares, 1-2 s mtime on some
        # Linux mounts) can give a pause and the following resume the same
        # mtime. The agent replaces the file atomically, so the new document
        # must still be picked up.
        with tempfile.TemporaryDirectory() as folder:
            control = Path(folder, 'controls.json')
            control.write_text(json.dumps({'revision': 1, 'starters': {'t': {'paused': True}}}), encoding='utf-8')
            stamp = control.stat().st_mtime_ns
            ops = RuntimeOps(str(control))
            clock = [100.0]
            ops._clock = lambda: clock[0]
            self.assertEqual(ops.try_admit('t')[0], 'paused')
            replacement = Path(folder, 'next.json')
            replacement.write_text(json.dumps({'revision': 2, 'starters': {'t': {'paused': False, 'maxConcurrent': 3}}}),
                                   encoding='utf-8')
            os.utime(replacement, ns=(stamp, stamp))
            os.replace(replacement, control)
            self.assertEqual(control.stat().st_mtime_ns, stamp)
            clock[0] += runtime_ops.CONTROL_REFRESH_SECONDS + .1
            self.assertIsNone(ops.try_admit('t'))
            self.assertEqual(ops.controls()['revision'], 2)

    def test_same_size_rewrite_in_place_with_the_same_mtime_is_reread(self):
        with tempfile.TemporaryDirectory() as folder:
            control = Path(folder, 'controls.json')
            control.write_text(json.dumps({'revision': 1, 'starters': {'t': {'paused': True}}}), encoding='utf-8')
            stamp = control.stat().st_mtime_ns
            ops = RuntimeOps(str(control))
            clock = [100.0]
            ops._clock = lambda: clock[0]
            self.assertEqual(ops.try_admit('t')[0], 'paused')
            control.write_text(json.dumps({'revision': 2, 'starters': {'t': {'paused': False}}}), encoding='utf-8')
            os.utime(control, ns=(stamp, stamp))
            clock[0] += runtime_ops.CONTROL_REFRESH_SECONDS + .1
            # Different length document: size change must be noticed.
            self.assertIsNone(ops.try_admit('t'))


if __name__ == '__main__':
    unittest.main()
