import json
from pathlib import Path
import unittest

from app.mapper import apply_function, execute, transform_value, validate_mapping_rules


class ExtendedFunctionsTests(unittest.TestCase):
    def test_exact_amounts_and_required_record_routing(self):
        self.assertEqual(apply_function('decimalSubtract','9007199254740993.01',['9007199254740993.00']),0.01)
        for args, expected in [
            (['divide','8',2],'0.12'), (['divide','8',2,'half-up'],'0.13'),
            (['multiply','-1.999',2,'truncate'],'-1.99'), (['add','9007199254740993.01',2],'9007199254740994.01')]:
            self.assertEqual(apply_function('decimalMath','1',args),expected)
        for args in [['divide',0,3], ['add','1',100], ['multiply','nan',2], ['add',1,True]]:
            with self.assertRaises(ValueError): apply_function('decimalMath',1,args)
        rows = [{'id':0,'items':[{'ok':False}]},{'id':'  ','items':[]},{'id':7,'items':[{'ok':None}]}]
        self.assertEqual(apply_function('partitionRequired', rows, [['id','items[1].ok']]),
            {'accepted':rows[:1], 'rejected':[{'position':2,'missing':['id','items[1].ok'],'record':rows[1]},
                                             {'position':3,'missing':['items[1].ok'],'record':rows[2]}]})
        with self.assertRaises(ValueError): apply_function('partitionRequired', rows, [['items[0]']])

    def test_bounded_patterns_and_output_validation(self):
        from unittest.mock import patch
        from app.mapper import MappingExecutionLimit
        for op, method in [('matches','search'), ('replace','sub'), ('tokenize','splititer')]:
            with patch('regex.'+method,side_effect=TimeoutError), self.assertRaises(MappingExecutionLimit):
                execute({},[{'target':'out','source':f'{op}("abc","a","x")'}],{'onMappingError':'skip-field'})
        self.assertEqual(apply_function('replace','abc',['(a)',r'\1-']),'a-bc')
        self.assertEqual(apply_function('base64Decode','TUlO\nQQ=='),'MINA')
        with self.assertRaises(ValueError): apply_function('base64Decode','!@#')
        with self.assertRaises(MappingExecutionLimit): apply_function('padLeft','x',[1000000000])
        with self.assertRaisesRegex(ValueError,'non-finite'):
            execute({},[{'target':'order','constant':{'amounts':[float('inf')]}}])
        with self.assertRaisesRegex(ValueError,'prohibited'):
            execute({},[{'target':'order','constant':'oops'}],{'targetSchema':False})

    def test_optional_mapping_functions_never_receive_internal_missing_marker(self):
        rules = [{'target':name,'source':expr,'omitMissing':True} for name,expr in [
            ('omitted','${input.optional}'),('hasValue','exists(${input.optional})'),
            ('text','concat("prefix",${input.optional})'),('fallback','coalesce(${input.optional},0)')]]
        self.assertEqual(execute({'input':{}},rules),{'hasValue':False,'text':'prefix','fallback':0})

    def test_group_member_sort_retains_original_child_paths(self):
        rules = [{'target':'sets','source':'${input.items}','operator':'for-each-group','groupBy':'code'},
                 {'target':'sets.members','source':'sortBy(current-group(), "rank")','operator':'for-each'},
                 {'target':'sets.members.name','source':'${input.items.name}'}]
        sample = {'items':[{'name':'B','code':2,'rank':2},{'name':'A','code':2,'rank':1}]}
        self.assertEqual(execute({'input':sample},rules),{'sets':[{'members':[{'name':'A'},{'name':'B'}]}]})

    def test_record_selection_keeps_order_types_and_missing_slots(self):
        rows = [{'id':'A','qty':0}, {'id':'B','qty':2}, {'id':'C','qty':2},
                {'id':'D'}, {'id':'E','qty':None}, {'id':'F','qty':5}]
        for op, ids in [('gt','F'),('gte','BCF'),('lt','A'),('lte','ABC'),('eq','BC'),('ne','AF')]:
            with self.subTest(op=op):
                result = apply_function('filterBy',rows,['qty',op,2])
                self.assertEqual(apply_function('pluck',result,['id']),list(ids))
        self.assertEqual(apply_function('pluck',rows,['qty']), [0,2,2,None,None,5])
        self.assertEqual(apply_function('partitionBy',rows,['qty','missing']),
                         {'matched':rows[3:5],'unmatched':rows[:3]+rows[5:]})
        self.assertEqual(apply_function('partitionBy',[],['qty','exists']),{'matched':[],'unmatched':[]})
        self.assertEqual(apply_function('filterBy',[{'x':False},{'x':0}],['x','eq',False]),[{'x':False}])
        self.assertEqual(apply_function('sortBy',rows,['qty','desc']), [rows[i] for i in [5,1,2,0,3,4]])
        self.assertEqual(apply_function('sortBy',rows,['qty']), [rows[i] for i in [0,1,2,5,3,4]])
        self.assertEqual([r['id'] for r in rows],list('ABCDEF'))
        self.assertEqual(apply_function('pluck',[{'prices':[{'net':3}]}],['prices[1].net']),[3])
        for name, args in [('filterBy',['qty','gt','0']),('filterBy',['qty','missing',1]),
                           ('partitionBy',['qty','unknown',1]),('sortBy',['qty','bad']),('pluck',['prices[0].net'])]:
            with self.assertRaises(ValueError): apply_function(name,rows,args)
        with self.assertRaisesRegex(ValueError,'one-based'):
            apply_function('pluck',[{'prices':[{'net':1}]}],['prices.net'])

    def test_json_identity_and_conditional_branches(self):
        from app.mapper import validate_output
        values = [False, 0, 0.0, '0', None, None, [True], [1], [1.0]]
        self.assertEqual(json.dumps(apply_function('distinctValues', values)), '[false, 0, "0", null, [true], [1]]')
        self.assertFalse(apply_function('equal', False, [0]))
        self.assertTrue(apply_function('notEqual', {'a':False}, [{'a':0}]))
        self.assertTrue(apply_function('deepEqual', {'a':1,'b':[2]}, [{'b':[2.0],'a':1.0}]))
        self.assertTrue(validate_output(values, {'uniqueItems':True}))
        self.assertFalse(validate_output([True,1,'1'], {'uniqueItems':True}))
        rule = {'target':'x','operator':'when-otherwise','condition':'${input.flag} = 1',
                'source':'"number"','otherwise':'"other"'}
        self.assertEqual(execute({'input':{'flag':True}},[rule]), {'x':'other'})
        self.assertEqual(execute({'input':{'flag':1.0}},[rule]), {'x':'number'})

    def test_expected_arithmetic_error_does_not_hide_fixture_errors(self):
        from app.transformation import run_cases
        config = {'mappings':[{'target':'ratio','source':'divide(10, ${last.qty})'}]}
        cases = [{'input':{'qty':0},'expectedError':'division by zero'},
                 {'input':{'qty':1},'expectedError':'division by zero'},
                 {'inputJson':'{','expectedError':'expecting property name'}]
        self.assertEqual([item['passed'] for item in run_cases(config,cases)['results']], [True,False,False])

    def test_studio_function_help_examples_match_the_mapping_engine(self):
        catalog = Path(__file__).parents[2] / 'frontend' / 'src' / 'mapper-function-examples.json'
        for name, example in json.loads(catalog.read_text(encoding='utf-8')).items():
            with self.subTest(function=name):
                args = ', '.join(json.dumps(value) for value in example['args'])
                result = execute({}, [{'target': 'result', 'source': f'{name}({args})'}],
                                 {'nullPolicy': 'keep', 'lookupTables': example.get('lookupTables', {})})['result']
                if example.get('variable'):
                    self.assertIsInstance(result, str)
                else:
                    self.assertEqual(result, example['result'])

    def test_integer_rounding_preserves_precision_and_fractional_behavior(self):
        large = 9007199254740993
        for function in ('round', 'roundHalfToEven', 'floor', 'ceiling', 'abs'):
            with self.subTest(function=function):
                self.assertEqual(apply_function(function, str(large)), large)
        self.assertEqual(apply_function('roundHalfToEven', 2.5), 2.0)
        self.assertEqual(apply_function('roundHalfToEven', 3.5), 4.0)
        self.assertEqual(apply_function('round', 1.256, [2]), 1.26)
        self.assertEqual(apply_function('abs', -2.5), 2.5)
        for function in ('round', 'roundHalfToEven', 'abs'):
            self.assertIsInstance(apply_function(function, 2), float)
        for function in ('round', 'roundHalfToEven'):
            self.assertEqual(apply_function(function, large, [-1_000_000_000]), 0)

    def test_collection_coercion_respects_schema_and_error_policy(self):
        schema = {'properties': {'ids': {'type': 'array', 'items': {'type': 'integer'}}}}
        self.assertEqual(validate_mapping_rules([{'target': 'ids', 'constant': [1, 2]}], schema), [])
        self.assertIn('ids[2]', validate_mapping_rules([{'target': 'ids', 'constant': [1, 'bad']}], schema)[0])
        xsd = ('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
               '<xs:element name="root"><xs:complexType><xs:sequence>'
               '<xs:element name="id" type="xs:integer" maxOccurs="unbounded"/>'
               '</xs:sequence></xs:complexType></xs:element></xs:schema>')
        self.assertEqual(validate_mapping_rules([{'target': 'root.id', 'constant': [1, 2]}], xsd), [])
        rule = {'target': 'ids', 'targetType': 'integer[]', 'source': '${input.ids}'}
        with self.assertRaisesRegex(ValueError, r'Expected integer\[\]'):
            execute({'input': {'ids': 7}}, [rule], {'typeCoercion': 'strict'})
        with self.assertRaisesRegex(ValueError, 'evaluation steps'):
            execute({'input': {'ids': list(range(5))}}, [rule], {'maxIterations': 4, 'onMappingError': 'skip-field'})
        self.assertEqual(execute({'input': {'ids': ['1', 'bad']}}, [rule], {'onMappingError': 'use-null'}), {'ids': None})

    def test_mapping_outputs_own_structured_values_and_report_target_conflicts(self):
        payload = {'profile': {'items': [{'label': 'original'}]}}
        result = execute({'input': payload}, [{'target': 'profile', 'source': '${input.profile}'}])
        result['profile']['items'][0]['label'] = 'updated'
        self.assertEqual(payload['profile']['items'][0]['label'], 'original')
        with self.assertRaisesRegex(ValueError, 'cannot map a child of non-object target profile'):
            execute({}, [{'target': 'profile', 'constant': ''}, {'target': 'profile.label', 'constant': 'updated'}])

    def test_mapping_error_recovery_handles_expressions_without_hiding_limits(self):
        rules = [
            {'target': 'inactive', 'operator': 'if', 'condition': 'false()', 'source': 'divide(1, 0)'},
            {'target': 'selected', 'source': 'ifThenElse(true(), 5, divide(1, 0))'},
            {'target': 'fallback', 'source': 'default("ready", divide(1, 0))'},
        ]
        expected = {'selected': 5, 'fallback': 'ready'}
        self.assertEqual(execute({}, rules), expected)
        actual_error = rules + [{'target': 'error', 'source': 'divide(1, 0)'}]
        with self.assertRaises(ZeroDivisionError):
            execute({}, actual_error)
        self.assertEqual(execute({}, actual_error, {'onMappingError': 'skip-field'}), expected)
        self.assertEqual(execute({}, actual_error, {'onMappingError': 'use-null'}), {**expected, 'error': None})
        with self.assertRaisesRegex(ValueError, 'evaluation steps'):
            execute({}, actual_error, {'maxIterations': 1, 'onMappingError': 'skip-field'})
        with self.assertRaises(ZeroDivisionError):
            execute({'rows': [1]}, [{'target': 'groups', 'operator': 'for-each-group',
                                    'source': 'rows', 'groupBy': 'divide(1, 0)'}],
                    {'onMappingError': 'skip-field'})

    def test_repeating_pipeline_can_use_a_named_lookup_table(self):
        rules = [{'target': 'entries', 'operator': 'for-each', 'source': '${input.rows}',
                  'functions': [{'name': 'lookupTable', 'args': ['rows', 'other']}]},
                 {'target': 'entries.code', 'source': '${vars.current.code}'}]
        value = {'input': {'rows': [{'code': 'A'}, {'code': 'B'}]}}
        self.assertEqual(execute(value, rules, {'lookupTables': {'rows': {"{'code': 'A'}": 'first'}}}),
                         {'entries': ['first', 'other']})

    def test_integer_math_preserves_values_beyond_binary_float_precision(self):
        value = 9007199254740993
        self.assertEqual(apply_function('toInteger', str(value)), value)
        self.assertEqual(apply_function('toInteger', f'{value}.99'), value)
        with self.assertRaisesRegex(ValueError, '4096 digits'):
            apply_function('toInteger', '1e1000000')
        self.assertEqual(apply_function('add', value, [2]), value + 2)
        self.assertEqual(apply_function('subtract', value, [2]), value - 2)
        self.assertEqual(apply_function('multiply', str(value), [2]), value * 2)
        self.assertEqual(apply_function('mod', value, [2]), 1)
        self.assertEqual(apply_function('sum', [value, 2]), value + 2)
        self.assertEqual(apply_function('min', [value, value + 1]), value)
        self.assertEqual(apply_function('max', [value, value + 1]), value + 1)

    def test_comparisons(self):
        cases = [('equal', 3, 3, True), ('notEqual', 3, 4, True),
                 ('greaterThan', 4, 3, True), ('lessThan', 3, 4, True),
                 ('greaterOrEqual', 3, 3, True), ('lessOrEqual', 3, 3, True),
                 ('equal', 'a', 'b', False), ('lessThan', 'a', 'b', True)]
        for name, left, right, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(apply_function(name, left, [right]), expected)

    def test_math_and_pipeline(self):
        for name, expected in [('add', 10), ('subtract', 6), ('multiply', 16), ('divide', 4), ('mod', 0)]:
            with self.subTest(name=name):
                self.assertEqual(apply_function(name, 8, [2]), expected)
        self.assertEqual(apply_function('floor', -1.2), -2)
        self.assertEqual(transform_value(7, [{'name': 'add', 'args': [2]}, {'name': 'mod', 'args': [4]}]), 1)
        with self.assertRaises(ZeroDivisionError):
            apply_function('divide', 8, [0])

    def test_group_and_top(self):
        rows = [{'product': {'name': 'A'}, 'price': 3}, {'product': {'name': 'B'}}, {'product': {'name': 'A'}, 'price': 4}]
        self.assertEqual(apply_function('group', rows, ['product.name']), [[rows[0], rows[2]], [rows[1]]])
        self.assertEqual(apply_function('group', [1, 2, 1]), [[1, 1], [2]])
        self.assertEqual(apply_function('top', [1, 9, 3, 7], [2]), [9, 7])
        self.assertEqual(apply_function('top', [1, 9, 3]), [9])
        self.assertEqual(apply_function('top', [], [2]), [])
        self.assertEqual(apply_function('top', [1], [0]), [])
        with self.assertRaises(ValueError):
            apply_function('top', [1], [-1])
