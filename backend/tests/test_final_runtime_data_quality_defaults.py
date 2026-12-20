"""Cleared editor fields and zero limits in the data-quality activities.

The editor saves "" when a user clears Redaction text or Token prefix; those
must fall back to the documented defaults. maxErrors 0 must be refused instead
of silently becoming 100.
"""
import json
import unittest

from app import data_quality
from app.faults import MinaFault


class MaskDefaultsTests(unittest.TestCase):
    def test_blank_redaction_text_uses_default(self):
        for blank in ('', '   '):
            result = data_quality.execute('data_mask', {'maskPaths': 'email', 'maskMode': 'redact', 'redactionText': blank},
                                          {'email': 'a@b.io'})
            self.assertEqual(result['payload']['email'], '[REDACTED]')

    def test_blank_token_prefix_uses_default(self):
        result = data_quality.execute('data_mask', {'maskPaths': 'card', 'maskMode': 'tokenize', 'tokenPrefix': '',
                                                    'maskSecret': 'token-key-0123456789'}, {'card': '4111111111111111'})
        self.assertTrue(result['payload']['card'].startswith('tok_'), result['payload']['card'])

    def test_explicit_values_are_kept(self):
        result = data_quality.execute('data_mask', {'maskPaths': 'email', 'maskMode': 'redact', 'redactionText': '#'},
                                      {'email': 'a@b.io'})
        self.assertEqual(result['payload']['email'], '#')


class MaxErrorsTests(unittest.TestCase):
    config = {'schemaText': json.dumps({'type': 'object', 'required': ['a', 'b', 'c']}), 'validationMode': 'report'}

    def test_zero_is_refused(self):
        for value in (0, '0'):
            with self.assertRaises(MinaFault) as caught:
                data_quality.execute('validate_document', {**self.config, 'maxErrors': value}, {})
            self.assertEqual(caught.exception.fault_type, 'VALIDATION_CONFIGURATION')
            self.assertIn('between 1 and 1000', str(caught.exception))

    def test_blank_uses_default_and_fractions_are_refused(self):
        for blank in (None, '', ' '):
            self.assertFalse(data_quality.execute('validate_document', {**self.config, 'maxErrors': blank}, {})['truncated'])
        with self.assertRaises(MinaFault):
            data_quality.execute('validate_document', {**self.config, 'maxErrors': 2.5}, {})
        capped = data_quality.execute('validate_document', {**self.config, 'maxErrors': '1'}, {})
        self.assertEqual(capped['errorCount'], 1)


if __name__ == '__main__':
    unittest.main()
