"""Java Invoke must not write inline source outside its private build folder.

The simple class name became the source file name, so a class name that is a
path (``C:\\x\\Evil`` or ``a/../../x/Evil``) wrote the inline source anywhere
the runtime user can write.
"""
import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.faults import RuntimeFault
from app.java_activity import java_invoke


class JavaInvokeClassNameTests(unittest.TestCase):
    def test_path_class_name_is_refused_before_anything_is_written(self):
        async def no_process(*args, **kwargs):
            raise AssertionError('no compiler or JVM may start for an invalid class name')

        with TemporaryDirectory() as folder, \
                patch('asyncio.create_subprocess_exec', no_process):
            target = Path(folder) / 'Planted'
            for name in (str(target), 'a.b/../../' + target.as_posix()):
                with self.subTest(name=name):
                    with self.assertRaises(RuntimeFault) as caught:
                        asyncio.run(java_invoke({'className': name, 'method': 'run', 'sourceCode': 'class Planted {}',
                                                 'mode': 'Source'}, {}))
                    self.assertEqual(caught.exception.fault_type, 'JAVA_CLASS_NOT_FOUND')
                    self.assertFalse(target.with_suffix('.java').exists())

    def test_ordinary_and_nested_class_names_are_accepted(self):
        from app.java_activity import _JAVA_CLASS_NAME
        for name in ('Greeter', 'com.example.Greeter', 'com.example.Outer$Inner', '_x.$y'):
            self.assertTrue(_JAVA_CLASS_NAME.fullmatch(name), name)


if __name__ == '__main__':
    unittest.main()
