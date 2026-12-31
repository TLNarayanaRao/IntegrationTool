"""The value the mapping assistant shows for one mapping, and reading a property by name."""
import unittest

from fastapi import HTTPException

from app.main import execute_mapping, mapper_evaluate, mapper_test
from app.mapper import validate_mapping_rules

PROPERTIES = [{'key': 'directory', 'value': '/data/in'}, {'key': 'limit', 'value': '25', 'data_type': 'integer'},
              {'key': 'on', 'value': 'true', 'data_type': 'boolean'}, {'key': 'sub', 'value': '${properties.directory}/sub'}]


def evaluate(source, document=None, **more):
    return mapper_evaluate({'rule': {'source': source}, 'document': document or {}, 'properties': PROPERTIES, **more})


class EvaluateTests(unittest.TestCase):
    def value(self, source, document=None, **more):
        result = evaluate(source, document, **more)
        self.assertTrue(result['present'], source)
        return result['value']

    def test_property_functions_give_the_property_value(self):
        for source in ('xpath2("project:getMinaProperty(\'directory\')")', 'xpath1("project:getMinaProperty(\'directory\')")',
                       'xpath2("project:getMinaProperty("directory")")', 'xpath2("project:getMinaProperty(\\"directory\\")")',
                       "getMinaProperty('directory')", 'project:getMinaProperty("directory")', '${properties.directory}'):
            with self.subTest(source=source):
                self.assertEqual(self.value(source), '/data/in')

    def test_property_types_and_references(self):
        self.assertEqual(self.value('${properties.limit}'), 25)
        self.assertEqual(self.value("getMinaProperty('limit')"), 25)
        self.assertIs(self.value('${properties.on}'), True)
        self.assertEqual(self.value("getMinaProperty('sub')"), '/data/in/sub')
        self.assertEqual(self.value("getMinaProperty('absent')"), '')
        self.assertEqual(self.value("upperCase(getMinaProperty('directory'))"), '/DATA/IN')

    def test_source_fields_come_from_the_typed_values(self):
        document = {'activities': {'Starter-payload': {'output': {'name': 'ana', 'rows': [{'q': 2}, {'q': 3}]}}},
                    'input': {'n': 4}, 'last': {'id': 'L1'}, 'vars': {'v': 'x'}}
        for source, expected in (('upperCase(${Starter-payload.name})', 'ANA'), ('${input.n}', 4), ('${last.id}', 'L1'), ('${vars.v}', 'x'),
                                 ('concat(${Starter-payload.name}, "-", ${input.n})', 'ana-4'), ('${Starter-payload.rows[2].q}', 3)):
            with self.subTest(source=source):
                self.assertEqual(self.value(source, document), expected)

    def test_conditions_and_a_field_left_out(self):
        rule = {'operator': 'if', 'condition': '${input.n} > 3', 'source': '"big"'}
        self.assertEqual(mapper_evaluate({'rule': rule, 'document': {'input': {'n': 4}}}), {'present': True, 'value': 'big'})
        self.assertEqual(mapper_evaluate({'rule': rule, 'document': {'input': {'n': 1}}}), {'present': False, 'value': None})

    def test_xpath_reads_the_previous_xml(self):
        self.assertEqual(self.value('xpath2("string(/order/id)")', {'last': '<order><id>7</id></order>'}), '7')
        self.assertEqual(self.value('xpath2("upper-case(\'a\')")'), 'A')

    def test_project_functions(self):
        functions = [{'name': 'label', 'parameters': ['value'], 'expression': 'concat("[", $value, "]")'}]
        self.assertEqual(self.value('custom:label("a")', customFunctions=functions), '[a]')

    def test_errors_are_plain(self):
        for source, message in (('nope("a")', "Unsupported mapper function 'nope'"), ('number("abc")', 'number: expected a number'),
                                ('getMinaProperty()', 'getMinaProperty expects one property name')):
            with self.subTest(source=source), self.assertRaises(HTTPException) as caught:
                evaluate(source)
            self.assertEqual(caught.exception.status_code, 400)
            self.assertTrue(caught.exception.detail.startswith(message), caught.exception.detail)
        for payload in ({}, {'rule': 'x'}, {'rule': {}, 'document': [1]}, {'rule': {}, 'customFunctions': {'a': 1}},
                        {'rule': {'source': '1'}, 'properties': {'a': 1}}, {'rule': {'source': '1'}, 'document': {'vars': 3}}):
            with self.subTest(payload=payload), self.assertRaises(HTTPException):
                mapper_evaluate(payload)

    def test_sample_test_has_the_properties_too(self):
        body = {'inputJson': '{"a": "x"}', 'mappings': [{'target': 'value', 'source': 'concat(${input.a}, ${properties.directory})'}]}
        self.assertEqual(mapper_test({**body, 'properties': PROPERTIES})['output'], {'value': 'x/data/in'})
        self.assertEqual(mapper_test(body)['output'], {'value': 'x'})

    def test_the_run_and_validation_know_the_function(self):
        document = {'properties': {'directory': '/d'}, 'input': {}}
        self.assertEqual(execute_mapping(document, [{'target': 't', 'source': "getMinaProperty('directory')"}], {}), {'t': '/d'})
        rules = [{'target': 't', 'source': "getMinaProperty('directory')"}, {'target': 'u', 'source': 'project:getMinaProperty("directory")'}]
        self.assertEqual(validate_mapping_rules(rules), [])


if __name__ == '__main__':
    unittest.main()
