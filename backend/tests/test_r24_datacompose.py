"""DataCompose Map & Test: saved cases compare numbers by value, and a template replaces old settings."""
from decimal import Decimal
import json
import unittest

from app.main import mapper_template, mapper_test
from app.transformation import differences, run_cases, template


class DataComposeToolsTests(unittest.TestCase):
    def test_a_captured_output_passes_at_once(self):
        # A comparison with a long number keeps exact values, so the output holds Decimal('0.2').
        rules = [{'target': 'n', 'source': 'multiply(${input.a}, 1)'}, {'target': 'small', 'source': 'min(${input.a}, 12345678901234567.89)'}]
        text = '{"a": 0.2, "b": 1e-7, "c": -3}'
        shown = mapper_test({'inputJson': text, 'mappings': rules})
        self.assertIsInstance(shown['output']['small'], Decimal)
        report = run_cases({'mappings': rules}, [{'name': 'a', 'inputJson': text, 'expectedJson': shown['outputText']}])
        self.assertTrue(report['passed'], report)

    def test_numbers_are_equal_by_value_and_still_exact(self):
        self.assertEqual(differences({'n': 0.2}, {'n': Decimal('0.2')}), [])
        self.assertEqual(differences(1e-07, Decimal('1E-7')), [])
        self.assertEqual(differences(3, Decimal('3.00')), [])
        self.assertEqual(len(differences(0.2, Decimal('0.20000000000000001'))), 1)
        self.assertEqual(len(differences(1, True)), 1)
        self.assertEqual(len(differences(1, '1')), 1)

    def test_template_names_the_settings_it_does_not_have(self):
        asset = json.loads(json.dumps(template({'mappings': [{'target': 'a', 'source': '1'}], 'trimStrings': True}, 'Orders', '1.0.0')))
        result = mapper_template({'asset': asset})
        self.assertIn('xmlStylesheet', result['absent'])
        self.assertIn('nullPolicy', result['absent'])
        self.assertFalse({'mappings', 'trimStrings', 'testCases'} & set(result['absent']))


if __name__ == '__main__':
    unittest.main()
