"""DataCompose round 3: randomized differential test.

A seeded generator builds small mappings (nested loops up to three levels with parent
references and position(), grouping, sorting, filters, conditions, nullPolicy and many
functions) over inputs with the awkward shapes real data has: empty, missing and null
collections, a single XML occurrence instead of an array, Unicode text (combining marks,
surrogate pairs, right-to-left), large integers and exact decimals.

Every mapping must give byte-identical JSON in Map & Test (/api/mapper/test), the engine
used by Run, Run itself, Debug and the exported Python engine. Activity Input mappings use
the same evaluator; the one documented difference is that they write a missing value as
null where DataCompose omits it, so that comparison ignores null members.

Before the round-3 fixes, 19 of the first 30 seeds differed: in Input mappings a function
argument whose path crosses an array (join(${input.orders.id}, "|"), sum(${input.orders.n}))
was "" instead of the sequence of values."""
import asyncio
import json
import random
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from app.json_exact import dumps_exact
from app.mapper import execute

STRINGS = ['Ada', 'zoë', ' spaced  out ', '', 'ÅNGSTRÖM', 'e\u0301clair', 'a\U0001F600b', 'שלום', '007', '12.50']
NUMBERS = [0, 1, -3, 7, 2 ** 60 + 1, 12345678901234567891, 0.1, 0.2, 2.675, 19.99, -2.5, 1e-7, 1234.5]


def make_input(rng):
    def line():
        taxes = [{'rate': rng.choice([0.1, 0.05, 0.2, 7])} for _ in range(rng.randint(0, 2))]
        return {'sku': rng.choice(STRINGS), 'qty': rng.choice([1, 2, 3, '4', 0]),
                'price': rng.choice([0.1, 19.99, 2.5, 3, 1234.5]),
                'taxes': taxes if len(taxes) != 1 or rng.random() < .5 else taxes[0]}

    def order(index):
        record = {'id': f'O{index}', 'cust': rng.choice(['C1', 'C2', 'C3']), 'name': rng.choice(STRINGS),
                  'n': rng.choice(NUMBERS), 'amt': rng.choice(NUMBERS), 'flag': rng.choice([True, False, None])}
        lines = [line() for _ in range(rng.randint(0, 3))]
        shape = rng.random()
        if shape < .15: pass                                     # absent collection
        elif shape < .3 and lines: record['lines'] = lines[0]    # single XML occurrence
        else: record['lines'] = lines                            # array, possibly empty
        if rng.random() < .2: record['name'] = None
        return record

    orders = [order(index) for index in range(rng.randint(0, 5))]
    data = {'orders': orders if len(orders) != 1 or rng.random() < .5 else orders[0],
            'title': rng.choice(STRINGS), 'x': rng.choice(NUMBERS), 'y': rng.choice(NUMBERS),
            'list': [rng.choice(NUMBERS) for _ in range(rng.randint(0, 4))]}
    if rng.random() < .2: data.pop('title')
    return data


def text_expression(rng, path):
    p = '${' + path + '}'
    other = rng.choice(['"lit"', '"Ü-ß"', '"x,y"', '7', '0.1', 'true'])
    return rng.choice([
        p, f'upperCase({p})', f'lowerCase({p})', f'concat({p}, "-", {other})', f'substring({p}, 2, 3)',
        f'substring({p}, 0, 2)', f'padLeft({p}, 6, "0")', f'padRight({p}, 6, "*")', f'normalizeSpace({p})',
        f'stringLength({p})', f'default({p}, "none")', f'replace({p}, "a", "b")', f'translate({p}, "abc", "ABC")',
        f'trim({p})', f'reverse({p})', f'contains({p}, "a")', f'startsWith({p}, "A")', f'string({p})',
        f'exists({p})', f'ifThenElse(exists({p}), {p}, "missing")', f'coalesce({p}, {other})', f'base64Encode({p})',
        f'hash({p}, "sha256")', f'urlEncode({p})', f'titleCase({p})', f'truncate({p}, 3)', f'prefix({p}, {other})',
    ])


def number_expression(rng, path):
    p = '${' + path + '}'
    k = rng.choice(['1.1', '3', '0.1', '12345678901234567.89', '-2', '100'])
    return rng.choice([
        p, f'add({p}, {k})', f'subtract({p}, {k})', f'multiply({p}, {k})', f'round({p}, 2)', f'round({p})',
        f'roundHalfToEven({p}, 1)', f'abs({p})', f'floor({p})', f'ceiling({p})', f'mod({p}, 3)',
        f'roundDecimal({p}, 2, "HALF_UP")', f'formatNumber({p}, "#,##0.00")', f'number({p})',
        f'max({p}, {k})', f'min({p}, {k})', f'clamp({p}, 0, 100)', f'string({p})',
        f'greaterThan({p}, 5)', f'equal({p}, 7)',
    ])


def make_case(rng, prefix):
    rules = []
    if rng.random() < .25:
        rules.append({'target': f'{prefix}.s', 'source': text_expression(rng, 'input.title')})
        rules.append({'target': f'{prefix}.n', 'source': number_expression(rng, 'input.x')})
        rules.append({'target': f'{prefix}.agg', 'source': rng.choice(
            ['sum(${input.list})', 'average(${input.list})', 'count(${input.list})', 'max(${input.list})',
             'count(${input.orders})', 'sum(${input.orders.n})', 'join(${input.orders.id}, "|")',
             'first(${input.orders.id})', 'distinctValues(${input.orders.cust})', 'count(${input.orders.lines})'])})
        if rng.random() < .5:
            rules.append({'target': f'{prefix}.cond', 'operator': 'if', 'source': '"yes"', 'condition': rng.choice(
                ['${input.x} > 5', '${input.title} = "Ada"', 'exists(${input.title}) and ${input.y} < 1',
                 'not(${input.x} = 0)'])})
        return rules
    loop = f'{prefix}.items'
    if rng.random() < .25:
        rules += [{'target': loop, 'operator': 'for-each-group', 'source': '${input.orders}', 'groupBy': 'cust'},
                  {'target': f'{loop}.key', 'source': 'current-grouping-key()'},
                  {'target': f'{loop}.count', 'source': 'count(current-group())'},
                  {'target': f'{loop}.n', 'source': 'position()'}]
        return rules
    loop_rule = {'target': loop, 'operator': 'for-each', 'source': '${input.orders}'}
    if rng.random() < .3:
        loop_rule.update(sortBy=rng.choice(['id', 'cust']), sortOrder=rng.choice(['ascending', 'descending']))
    elif rng.random() < .25:
        loop_rule['source'] = 'filterBy(${input.orders}, "cust", "eq", "C1")'
    rules.append(loop_rule)
    rules.append({'target': f'{loop}.id', 'source': '${input.orders.id}'})
    rules.append({'target': f'{loop}.pos', 'source': 'position()'})
    name = {'target': f'{loop}.name', 'source': text_expression(rng, 'input.orders.name')}
    if rng.random() < .4:
        name['nullPolicy'] = rng.choice(['omit', 'empty-string', 'null'])
    rules.append(name)
    rules.append({'target': f'{loop}.v', 'source': number_expression(rng, 'input.orders.amt')})
    if rng.random() < .3:
        rules.append({'target': f'{loop}.big', 'operator': 'if', 'condition': '${input.orders.n} > 5', 'source': '"big"'})
    if rng.random() < .7:
        inner = f'{loop}.lines'
        rules += [{'target': inner, 'operator': 'for-each', 'source': rng.choice(['${input.orders.lines}', './lines'])},
                  {'target': f'{inner}.sku', 'source': rng.choice(['${input.orders.lines.sku}', './sku'])},
                  {'target': f'{inner}.parent', 'source': rng.choice(['${input.orders.id}', '../id', 'parent-item()/id'])},
                  {'target': f'{inner}.pos', 'source': 'position()'},
                  {'target': f'{inner}.total', 'source': 'multiply(${input.orders.lines.qty}, ${input.orders.lines.price})'}]
        if rng.random() < .6:
            third = f'{inner}.taxes'
            rules += [{'target': third, 'operator': 'for-each', 'source': '${input.orders.lines.taxes}'},
                      {'target': f'{third}.rate', 'source': '${input.orders.lines.taxes.rate}'},
                      {'target': f'{third}.order', 'source': rng.choice(['${input.orders.id}', '../../id'])},
                      {'target': f'{third}.sku', 'source': rng.choice(['${input.orders.lines.sku}', '../sku'])},
                      {'target': f'{third}.pos', 'source': 'position()'}]
    return rules


def make_mapping(seed, cases=6):
    rng = random.Random(seed)
    rules = []
    for index in range(cases):
        rules.extend(make_case(rng, f'c{index}'))
    return rules, make_input(rng)


def context(data):
    return {'input': json.loads(json.dumps(data)), 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}


def input_mappings(rules):
    result = {}
    for rule in rules:
        rule = dict(rule)
        target, operator = rule.pop('target'), rule.pop('operator', None)
        result[target] = {'$rule': operator, **rule} if operator else (
            rule['source'] if len(rule) == 1 else {'$rule': 'direct', **rule})
    return result


def without_nulls(value):
    if isinstance(value, dict): return {key: without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list): return [without_nulls(item) for item in value]
    return value


def project(rules):
    activities = [dict(id='Start', name='Start', type='start', config={}),
                  dict(id='DataCompose', name='DataCompose', type='mapper', config={'mappings': rules}),
                  dict(id='End', name='End', type='end', config={'inputMappings': {'result': '${last}'}})]
    return dict(id='differential', name='Differential', resources=[], tasks=[dict(
        id='main', name='Main', kind='starter', groups=[], activities=activities,
        transitions=[dict(id=f't{i}', source=a['id'], target=b['id']) for i, (a, b) in enumerate(zip(activities, activities[1:]))])])


class DifferentialParityTests(unittest.TestCase):
    maxDiff = None
    SEEDS = range(40)

    def outcome(self, function):
        try:
            return 'ok', dumps_exact(function(), sort_keys=True)
        except Exception as error:  # every path must fail too, not necessarily with the same wording
            return 'error', type(error).__name__

    def test_map_and_test_engine_run_and_input_mappings_agree(self):
        from app.main import mapper_test
        from app.models import Project
        from app.runtime import WorkflowRuntime

        def map_and_test(rules, data):
            response = mapper_test({'input': data, 'mappings': rules})
            if not isinstance(response, dict): raise ValueError(json.loads(response.body)['detail'])
            return response['output']

        def run(rules, data):
            studio = Project.model_validate(project(rules))
            result = asyncio.run(WorkflowRuntime().run(studio.tasks[0], data, resources={}, project=studio))
            if result.status != 'completed': raise ValueError('run failed')
            return result.output

        failures = 0
        for seed in self.SEEDS:
            rules, data = make_mapping(seed)
            engine = self.outcome(lambda: execute(context(data), rules))
            failures += engine[0] == 'error'
            with self.subTest(seed=seed):
                self.assertEqual(self.outcome(lambda: map_and_test(rules, data)), engine, 'Map & Test')
                self.assertEqual(self.outcome(lambda: run(rules, data)), engine, 'Run')
                expected = self.outcome(lambda: without_nulls(execute(context(data), rules)))
                inputs = self.outcome(lambda: without_nulls(WorkflowRuntime().map_input_values(input_mappings(rules), context(data))))
                self.assertEqual(inputs[0], expected[0], 'Input mappings')
                if expected[0] == 'ok':
                    self.assertEqual(inputs, expected, 'Input mappings')
        # The generator is meant to produce working mappings; most seeds must succeed.
        self.assertLess(failures, len(self.SEEDS) // 4)

    def test_debug_and_exported_engine_agree_with_run(self):
        from tests import test_python_mapper_parity as parity
        from app.raw_python import engine_python_files
        helper = parity.PythonMapperParityTests('test_named_xpath_properties_survive_profile_filtering')
        for seed in (3, 8, 29):
            rules, data = make_mapping(seed)
            with self.subTest(seed=seed):
                expected = execute(context(data), rules)
                helper.assert_studio(project(rules), data, expected)  # Run, then Debug (continue)
                files = engine_python_files(project(rules), {'local': []})
                with tempfile.TemporaryDirectory() as directory:
                    for name, body in files.items():
                        path = Path(directory) / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(body)
                    archive = parity.run_archive([sys.executable, '-m', 'application.main'], directory, data)
                self.assertEqual(archive.returncode, 0, archive.stderr)
                # Byte-identical JSON: same keys, order-independent, every number as written.
                self.assertEqual(dumps_exact(json.loads(archive.stdout, parse_float=Decimal), sort_keys=True),
                                 dumps_exact(json.loads(dumps_exact(expected), parse_float=Decimal), sort_keys=True))


if __name__ == '__main__':
    unittest.main()
