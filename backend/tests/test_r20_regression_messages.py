"""Regression fixes: readable mapping function errors and odd web addresses."""
import unittest

from fastapi.testclient import TestClient

from app import main
from app.mapper import apply_function


class FunctionMessageTests(unittest.TestCase):
    def test_wrong_arguments_never_show_python_internals(self):
        for name, value, arguments, expected in (
                ('indexOf', 'order', [None], 'null'), ('indexOf', 'order', [[]], 'array'), ('indexOf', 'order', [{}], 'object'),
                ('jsonDiff', None, [1, 2], 'too many arguments'), ('aggregateRecords', None, ['a', 'b', 'c'], 'too many arguments')):
            with self.assertRaises(ValueError) as raised:
                apply_function(name, value, arguments)
            message = str(raised.exception)
            self.assertIn(expected, message, name)
            self.assertNotRegex(message, r'positional|must be str|\(\)|NoneType', name)

    def test_correct_calls_are_unchanged(self):
        self.assertEqual(apply_function('indexOf', 'order', ['d']), 2)


class WebAddressTests(unittest.TestCase):
    def test_odd_file_names_are_not_found(self):
        if not any(getattr(route, 'name', '') == 'studio' or type(getattr(route, 'app', None)).__name__ == 'StudioFiles' for route in main.app.routes):
            self.skipTest('Studio is not built')
        client = TestClient(main.app, base_url='http://127.0.0.1', raise_server_exceptions=False)
        for name in ('a:b', 'x|y', 'con'):
            self.assertEqual(client.get(f'/{name}').status_code, 404, name)


if __name__ == '__main__':
    unittest.main()
