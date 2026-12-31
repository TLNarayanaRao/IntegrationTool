"""The exported engine beside Studio Run: random projects, time limits, command-line settings,
start-up messages, required packages, runtime status files and the cost of an export."""
import asyncio
import copy
import inspect
import json
import logging
import os
import random
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

from app import engine_handoff, http_server, mapper
from app.http_transport import HTTPFault
from app.models import Project
from app.raw_python import engine_python_files, python_archive_requirements
from app.raw_python_support import runtime_ops
from app.raw_python_support.command_line import build_parser, job_seconds
from app.raw_python_support.deployment_values import deployment_overrides
from app.runtime import WorkflowRuntime
from backend.tests.test_cp_engine_hooks import clean_environment, task

# ---------------------------------------------------------------- random projects
NAMES = ['class', 'None', 'my step', 'Größe Ö', '数据 步骤', "it's \"quoted\"", 'back\\slash\\n', '${input.v}', 'emoji 😀', 'x' * 180, 'os', 'success', 'build_task', 'a#b', '{curly}', 'tab\tname', 'new\nline', '-dash-', '1st', '__debug__', 'end', 'on_error','Activity', "'''", 'CON', 'NUL', '\u0130stanbul', 'ﬁne']
VALUES = ['${input.n}', 'add(${input.n}, 1)', 'concat("a", ${input.s})', '${vars.x}', '${input.items}', '${last}', 'true', '"text"', '3', '007', '${input.missing}', '${properties.odd key.Ü}', '${properties.app.json}', '${context.environment}', '${context.applicationVersion}', '${context.applicationName}', 'upper-case(${input.s})', 'if-then-else(${input.n} > 3, "big", "small")', 'count(${input.items})', '${context.taskId}','${context.properties}','${context.properties.class}','${vars.jv}','${vars.it.id}','${vars.ix}','${vars.currentIndex}','${vars.currentElement}','lookup("codes", ${input.s})','custom:twice(${input.n})', 'join(${input.items.id}, ",")', '${input.items[1].id}', '1.10', '${input.dec}', 'multiply(${input.dec}, 3)']
CONDS = ['${input.n} > 3', '${input.s} = "b"', 'not(${input.n} > 3)', '${vars.x} = 1', 'true', 'false', '${input.missing} = ""', 'count(${input.items}) >= 2', '${input.n} > 3 and ${input.s} = "a"']
class Gen:
    def __init__(self, rng, subs): self.r, self.subs = rng, subs
    def task(self, tid, kind='starter', depth=0):
        self.acts, self.edges, self.groups, self.n = [], [], [], 0
        self.kind = kind
        head = self.add('start', {}); 
        first, tail = self.block(depth, self.r.randint(2, 5))
        self.edge(head, first)
        end = self.add('end', {'inputMappings': {'x': '${vars.x}', 'y': '${vars.y}', 'last': '${last}', 'z': self.r.choice(VALUES), 'g': '${vars.acc}', 'err': '${context.error.type}', 'grp': '${context.group.name}'}} if self.r.random() < .85 else {})
        for t in tail: self.edge(t, end)
        if self.r.random() < .5:
            c = self.add('catch', self.r.choice([{}, {'catchAll': False, 'errorType': 'E1'}, {'errorCode': 'C2'}]))
            e = self.add('end', {'inputMappings': {'type': '${context.error.type}', 'msg': '${context.error.message}', 'd': '${context.error.details}', 'x': '${vars.x}'}})
            self.edge(c, e)
        t = {'id': tid, 'name': self.r.choice(NAMES) + ' ' + tid, 'kind': kind, 'activities': self.acts, 'transitions': self.edges, 'groups': self.groups,
             'task_variables': [{'name': 'x', 'value': self.r.choice([0, None, 'v', [1, 2]])}, {'name': 'y', 'value': {'a b': 1, 'class': None}}]}
        if self.r.random() < .3: t['tracked_fields'] = [{'name': 'key', 'expression': '${input.s}', 'mask': self.r.random() < .5}]
        return t
    def add(self, kind, cfg):
        self.n += 1
        nid = self.r.choice(['s', 'S-', 'Ünit ', 'class']) + str(self.n)
        self.acts.append({'id': nid, 'type': kind, 'name': self.r.choice(NAMES + [nid] * 20), 'config': cfg}); return nid
    def edge(self, a, b, kind='success', cond=''):
        self.edges.append({'id': f'e{len(self.edges)}', 'source': a, 'target': b, 'type': kind, 'condition': cond, 'label': self.r.choice(['', '', 'l "q" \\'])})
    def simple(self, ingroup=False):
        r = self.r; k = r.randrange(11)
        if k < 4: return self.add('basic', {'operation': 'assign', 'variable': r.choice('xy'), 'inputMappings': {'value': r.choice(VALUES)}})
        if k == 4: return self.add('log', {'level': r.choice(['INFO', 'warn', 'ERROR']), 'inputMappings': {'message': r.choice(VALUES)}, **({'includePayload': True} if r.random() < .5 else {})})
        if k == 5: return self.add('basic', {'operation': 'empty'})
        if k == 6: return self.add('mapper', {'mappings': [{'source': '${input.s}', 'target': 'a.b'}, {'source': r.choice(VALUES), 'target': 'c d'}]})
        if k == 7: return self.add('basic', {'operation': 'set_shared_variable', 'name': 'jv', 'scope': 'job', 'inputMappings': {'value': r.choice(VALUES)}})
        if k == 8: return self.add('throw', {'message': 'boom "x"', 'errorType': r.choice(['E1', 'E2']), 'code': r.choice(['C1', 'C2']), 'details': {'k': [1, {'class': 2}]}, 'errorPolicy': r.choice([{'action': 'continue'}, {'action': 'continue', 'outputVariable': 'pol'}, {'action': 'ignore'}, {'action': 'retry', 'retryCount': 2, 'retryDelay': 0}, {}])})
        if k == 9 and self.subs: return self.add('call_task', {'taskId': r.choice(self.subs), 'spawn': r.random() < .15, 'inputMappings': r.choice([{'n': '${input.n}', 's': '"b"', 'items': '${input.items}'}, {'payload': '${input}'}, {'payload': '${last}'}, {}, {'n': '4', '$properties.0.name': '"alpha é"', '$properties.0.value': '${input.s}', '$properties.1.name': '"class"', '$properties.1.value': '${input.dec}'}]), 'outputName': r.choice(['', 'co'])})
        return self.add('python', {'function': 'go', 'sourceCode': 'def json_text(v):\n    return [k for k in v]\n\ndef go(payload):\n    return {"r": len(json_text(payload)), "q": "\\\\ \'\'\' é"}\n', 'inputMappings': {'a': '${input.s}'}})
    def block(self, depth, n):
        prev_tail, first = None, None
        for _ in range(n):
            f, t = self.piece(depth)
            if first is None: first = f
            else:
                for x in prev_tail: self.edge(x, f)
            prev_tail = t
        return first, prev_tail
    def piece(self, depth):
        r = self.r; k = r.random()
        if depth >= 2 or k < .45:
            a = self.simple(); return a, [a]
        if k < .55:  # conditional split and join
            a, b, c, j = self.simple(), self.simple(), self.simple(), self.add('basic', {'operation': 'empty'})
            self.edge(a, b, 'success_condition', r.choice(CONDS)); self.edge(a, c, 'success_no_match'); self.edge(b, j); self.edge(c, j); return a, [j]
        if k < .63:  # parallel
            a, b, c, j = self.simple(), self.simple(), self.simple(), self.add('basic', {'operation': 'empty'})
            for x in (b, c): self.edge(a, x); self.edge(x, j)
            return a, [j]
        if k < .70:  # error transition
            a, b, j = self.add('throw', {'message': 'edge', 'errorType': 'E2'}), self.simple(), self.add('basic', {'operation': 'empty'})
            self.edge(a, j); self.edge(a, b, 'error'); self.edge(b, j); return a, [j]
        kind = r.choice(['if', 'while', 'for_each', 'iterate', 'repeat', 'repeat_on_error', 'scope', 'none', 'critical_section', 'parallel_for_each'])
        start = len(self.acts)
        gid = f'g{len(self.groups)}'; g = {'id': gid, 'type': kind, 'name': r.choice(NAMES), 'member_activity_ids': [], 'config': {}}; self.groups.append(g)
        first, tail = self.block(depth + 1, r.randint(1, 3))
        members = [a['id'] for a in self.acts[start:]]
        nested = set()
        for o in self.groups:
            if o is not g and o.get('_m') and set(o['_m']) <= set(members):
                if not o.get('parent_group_id'): o['parent_group_id'] = gid
                nested |= set(o['_m'])
        g['_m'] = members; g['member_activity_ids'] = [m for m in members if m not in nested]
        g['config'] = {'if': {'condition': r.choice(CONDS)}, 'while': {'condition': r.choice(['${vars.index} < 4', '${vars.index} <= ${input.n}'])},
            'for_each': r.choice([{'source': '${input.items}', 'accumulateOutput': True, 'accumulatorVariable': 'acc'}, {'start': 1, 'end': 3}, {'source': '${input.items}', 'batchSize': 2}, {'source': '${input.items}', 'currentElementName': 'it', 'indexVariable': 'ix'}]),
            'iterate': {'source': '${input.items}', 'preservePayload': True}, 'repeat': r.choice([{'count': 3}, {'count': '${input.n}', 'condition': '${vars.index} >= 2'}]),
            'repeat_on_error': {'retryCount': 2, 'retryIntervalSeconds': 0, 'resetOnRetry': r.random() < .5}, 'scope': {'variables': [{'name': 'loc', 'value': '${input.s}'}], 'onError': 'continue'},
            'none': {}, 'critical_section': {'lockName': 'L ü'}, 'parallel_for_each': {'source': '${input.items}', 'maxConcurrency': 1}}[kind]
        return first, tail
def random_project(seed, count):
    rng = random.Random(seed); subs = []; tasks = []
    for i in range(count):
        kind = 'subtask' if i < count // 6 else 'starter'
        t = Gen(rng, list(subs)).task(rng.choice(['t', 'T-', 'Ta sk', 'ü', 'class']) + f'{i}', kind)
        for g in t['groups']: g.pop('_m', None)
        if kind == 'subtask': subs.append(t['id'])
        tasks.append(t)
    return {'id': 'corpus ü', 'name': "Corpus 'q' \"d\" ü", 'packaging': {'version': '2.3.1'}, 'tasks': tasks,
            'custom_functions': [{'id': 'f', 'name': 'twice', 'parameters': ['n'], 'expression': 'add($n, $n)'}],
            'lookup_tables': {'codes': {'*': {'a': 'Alpha', 'b': 7, 'é "': None}, 'local': {'a': 'Local'}}},
            'properties': {'local': [{'key': 'odd key.Ü', 'value': 'pr\\op "q"\n2'}, {'key': 'app.json', 'value': '{"a": [1, {"class": 1.50}]}', 'data_type': 'json'}, {'key': 'class', 'value': 5, 'data_type': 'integer'}]}, 'active_environment': 'local'}
INPUTS = [{'n': 5, 's': 'a', 'items': [{'id': 1}, {'id': 2}, {'id': 3}], 'dec': 0.1}, {'n': 2, 's': 'b', 'items': [], 'dec': 12345678901234567890}, {'n': 1, 's': 'é', 'items': [{'id': 'x'}]}]
VOLATILE = re.compile(r'\d+\.\d{3} ms')
def clean(v):
    if isinstance(v, dict): return {k: clean(x) for k, x in v.items() if k != 'stackTrace'}
    if isinstance(v, (list, tuple)): return [clean(x) for x in v]
    if isinstance(v, str): return re.split(r'stackTrace|Traceback \(most', v)[0]  # the rest names files of the engine
    return v
def repr_(v): return repr(clean(v))
def summary(result, tid):
    logs = [[e.get('level'), e.get('kind'), VOLATILE.sub('T', clean(str(e.get('message')))), e.get('activityId'), repr_(e.get('payload'))] for e in result.logs]
    logs.sort(key=repr)
    return {'status': result.status, 'output': repr_(result.output), 'error': repr_((result.task_outputs.get(tid) or {}).get('error')), 'logs': logs,
            'acts': {k: repr_({a: b for a, b in v.items() if a not in ('_x',)}) for k, v in (result.task_outputs.get(tid) or {}).get('activities', {}).items()}, 'tracked': repr_(result.tracked_fields)}
async def runall(rt, p, props, together):
    async def one(t, i):
        r = await asyncio.wait_for(rt.run(t, json.loads(json.dumps(INPUTS[i])), {x.id: x for x in p.resources}, props, project=p), 20)
        return summary(r, t.id)
    jobs = [(t, i) for t in p.tasks for i in range(len(INPUTS))]
    if together: res = await asyncio.gather(*(one(*j) for j in jobs))
    else: res = [await one(*j) for j in jobs]
    await rt.drain_background()
    return {f'{t.id}#{i}': r for (t, i), r in zip(jobs, res)}


def export(folder, project, profiles=None):
    """Write the engine of ``project`` into ``folder`` and return the validated project."""
    model = Project.model_validate(project)
    rows = profiles or {name: [item.model_dump(mode='json') for item in items] for name, items in model.properties.items()} or {'local': []}
    for path, data in engine_python_files(model.model_dump(mode='json'), rows).items():
        target = Path(folder, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return model


def start():
    return ('start', 'start', {})


def end(**mappings):
    return ('end', 'end', {'inputMappings': mappings} if mappings else {})


def sleep(milliseconds):
    return ('wait', 'basic', {'operation': 'sleep', 'duration': milliseconds, 'unit': 'milliseconds'})


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


EXPORT_RUN = """
import asyncio, json, logging, sys
from pathlib import Path
logging.disable(logging.CRITICAL)
sys.path[:0] = [sys.argv[1]] + json.loads(sys.argv[3])
import application.main as engine
import test_r24_export_checks as checks
project = engine.prepare()
result = asyncio.run(checks.runall(engine.RUNTIME, project, engine._properties(project, project.active_environment), True))
Path(sys.argv[2]).write_text(json.dumps(result), encoding='utf-8')
"""


class StudioAndExportTests(unittest.TestCase):
    def test_random_projects_give_the_same_result(self):
        """Loops, groups, error paths, Sub Tasks, parallel branches, variables and odd names."""
        here = Path(__file__).resolve().parent
        for seed in (101, 102):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                model = export(folder, random_project(seed, 40))
                properties = {item.key: item.value for item in model.properties['local']}
                logging.disable(logging.CRITICAL)
                try:
                    studio = json.loads(json.dumps(asyncio.run(runall(WorkflowRuntime(), model, properties, False))))
                finally:
                    logging.disable(logging.NOTSET)
                self.assertGreater(sum(item['status'] == 'completed' for item in studio.values()), 20)
                output = Path(folder, 'result.json')
                paths = [str(here), str(here.parent), str(here.parents[1])]
                run = subprocess.run([sys.executable, '-W', 'ignore', '-c', EXPORT_RUN, folder, str(output), json.dumps(paths)], cwd=folder,
                                     env=clean_environment(PYTHONIOENCODING='utf-8'), capture_output=True, text=True, encoding='utf-8', timeout=110)
                self.assertEqual(run.returncode, 0, run.stderr[-3000:])
                engine = json.loads(output.read_text(encoding='utf-8'))
                self.assertEqual(set(engine), set(studio))
                for job, expected in studio.items():
                    self.assertEqual(engine[job], expected, (seed, job))


class CommandLineTests(unittest.TestCase):
    """One exported application, run as an operator runs it."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.root = Path(cls.folder.name)
        rows = [{'key': key, 'value': value, 'data_type': kind} for key, value, kind in (
            ('region', 'EU', 'string'), ('limit', 5, 'integer'), ('on', False, 'boolean'), ('shape', '{"a":1}', 'json'), ('db.pwd', '', 'password'))]
        cls.project = {'id': 'r24', 'name': 'R24 app', 'packaging': {'version': '3.4.5'}, 'tasks': [
            task('echo', [start(), end(word='${input.word}', region='${properties.region}', limit='${properties.limit}', on='${properties.on}',
                                       version='${context.applicationVersion}', correlation='${context.correlationId}')]),
            task('slow', [start(), ('before', 'basic', {'operation': 'empty'}), sleep(20000), end()]),
            task('nap', [start(), sleep(150), end(done='yes')]),
            task('quick', [start(), end(done='yes')]),
            task('perhaps', [start(), ('wait', 'basic', {'operation': 'sleep', 'duration': '${input.ms}', 'unit': 'milliseconds'}), end(ms='${input.ms}')]),
            task('spawner', [start(), ('go', 'call_task', {'taskId': 'broken', 'spawn': True}), end(done='yes')]),
            task('broken', [start(), ('stop', 'throw', {'message': 'lost failure'}), end()])],
            'resources': [{'id': 'web', 'type': 'http', 'name': 'Web', 'config': {'baseUrl': 'http://127.0.0.1:1', 'headers': {'X-A': 'one'}}}],
            'properties': {'local': rows, 'my prod \u00fc': [{**row, 'value': 'US'} if row['key'] == 'region' else row for row in rows]}, 'active_environment': 'local'}
        export(cls.root, cls.project)

    def run_app(self, *options, **environment):
        return subprocess.run([sys.executable, 'run.py', *options], cwd=self.root, capture_output=True, timeout=60, encoding='utf-8',
                              env=clean_environment(MINA_DATA_DIR=str(self.root / 'data'), **environment))

    def output(self, *options, **environment):
        result = self.run_app(*options, **environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def refused(self, text, *options, code=2, **environment):
        result = self.run_app(*options, **environment)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertIn(text, result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn('never awaited', result.stderr)
        return result

    # version
    def test_the_application_version_reaches_the_jobs(self):
        self.assertEqual(self.output('--task', 'echo')['version'], '3.4.5')

    def test_version_option(self):
        result = self.run_app('--version')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertRegex(result.stdout, r'^R24 app 3\.4\.5 \(r24, Python 3\.\d+\.\d+\)\n$')

    # --set
    def test_set_wins_over_every_other_source(self):
        answer = self.output('--task', 'echo', '--set', 'region=a=b c', '--set', 'limit=7', '--set', 'on=yes', **{
            'MINA_PROP_region': 'env', 'MINA_SECRET_VALUES': '{"region": "secret"}'})
        self.assertEqual((answer['region'], answer['limit'], answer['on']), ('a=b c', 7, True))
        self.assertEqual(self.output('--task', 'echo', **{'MINA_PROP_region': 'env', 'MINA_SECRET_VALUES': '{"region": "secret"}'})['region'], 'secret')

    def test_set_may_be_repeated_and_empty(self):
        self.assertEqual(self.output('--task', 'echo', '--set', 'region=x', '--set', 'region=')['region'], '')

    def test_set_applies_to_the_chosen_environment(self):
        self.assertEqual(self.output('--task', 'echo', '--environment', 'my prod \u00fc')['region'], 'US')
        self.assertEqual(self.output('--task', 'echo', '--environment', 'my prod \u00fc', '--set', 'region=X')['region'], 'X')

    def test_set_refuses_an_unknown_name(self):
        self.refused("--set names unknown properties of environment 'local': regoin", '--task', 'echo', '--set', 'regoin=x')

    def test_set_refuses_a_wrong_type(self):
        self.refused('limit', '--task', 'echo', '--set', 'limit=many')

    def test_set_needs_a_name_and_a_value(self):
        for wrong in ('region', '=x', ' =x'):
            self.refused('expected <property>=<value>', '--task', 'echo', '--set', wrong)

    def test_set_is_shown_as_the_source(self):
        report = self.output('--show-config', '--set', 'region=X', '--set', 'resources.web.config.baseUrl=http://127.0.0.1:2')
        row = next(item for item in report['properties'] if item['key'] == 'region')
        self.assertEqual((row['value'], row['source'], row['packagedValue']), ('X', 'command line', 'EU'))
        self.assertEqual(report['connections'][0]['config']['baseUrl'], 'http://127.0.0.1:2')
        self.assertEqual(report['connections'][0]['overridden'], {'baseUrl': 'command line'})

    def test_set_counts_for_the_check(self):
        self.assertTrue(json.loads(self.run_app('--check', '--set', 'region=x').stdout)['ready'])
        result = self.run_app('--check', '--set', 'limit=many')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(json.loads(result.stdout)['ready'])

    # --correlation-id
    def test_the_correlation_id_of_a_job(self):
        result = self.run_app('--task', 'echo', '--correlation-id', 'order-17')
        self.assertEqual(json.loads(result.stdout)['correlation'], 'order-17')
        self.assertIn('"correlationId": "order-17"', result.stderr)

    def test_the_input_names_its_own_correlation(self):
        self.assertEqual(self.output('--task', 'echo', '--correlation-id', 'a', '--input', '{"correlationId": "b"}')['correlation'], 'b')

    def test_the_correlation_id_needs_one_job(self):
        self.refused('--correlation-id requires --task', '--correlation-id', 'x')
        self.refused('--correlation-id requires --task', '--task', 'echo', '--batch-file', 'a', '--correlation-id', 'x')

    # --job-timeout
    def test_a_job_over_the_limit_fails(self):
        started = time.monotonic()
        result = self.refused('took longer than 0.3 seconds', '--task', 'slow', '--job-timeout', '0.3', code=1)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn('Task slow was stopped in wait', result.stderr)
        self.assertIn('"faultType": "JOB_TIMEOUT"', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_the_limit_from_the_environment(self):
        self.refused('took longer than 0.3 seconds', '--task', 'slow', code=1, MINA_JOB_TIMEOUT_SECONDS='0.3')

    def test_the_option_wins_over_the_environment(self):
        self.assertEqual(self.output('--task', 'nap', '--job-timeout', '0', MINA_JOB_TIMEOUT_SECONDS='0.01'), {'done': 'yes'})

    def test_a_job_within_the_limit_is_unchanged(self):
        self.assertEqual(self.output('--task', 'nap', '--job-timeout', '30'), {'done': 'yes'})
        self.assertEqual(self.output('--task', 'quick', '--raw-output', '--job-timeout', '30'), {'done': 'yes'})

    def test_a_wrong_limit_is_refused(self):
        for wrong in ('-1', 'soon', 'nan', 'inf'):
            self.refused('expected a number of seconds, 0 or more', '--task', 'quick', f'--job-timeout={wrong}')
            self.refused('MINA_JOB_TIMEOUT_SECONDS: expected a number', '--task', 'quick', MINA_JOB_TIMEOUT_SECONDS=wrong)

    def test_the_limit_counts_per_job_in_a_batch(self):
        lines = self.root / 'jobs.jsonl'
        lines.write_text('{"ms": 0}\n{"ms": 20000}\n{"ms": 1}\n', encoding='utf-8')
        output = self.root / 'jobs.out'
        result = self.run_app('--task', 'perhaps', '--batch-file', str(lines), '--output-file', str(output), '--job-timeout', '2', '--concurrency', '3')
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = [json.loads(line) for line in output.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(sorted(row['status'] for row in rows), ['completed', 'completed', 'failed'])
        self.assertIn('took longer than 2 seconds', json.dumps(rows))

    def test_a_replayed_job_has_the_limit_and_its_fault(self):
        record = self.root / 'job.json'
        record.write_text(json.dumps({'taskId': 'slow', 'input': {}, 'mode': 'task'}), encoding='utf-8')
        result = self.run_app('--replay-file', str(record), '--job-timeout', '0.3')
        self.assertEqual(result.returncode, 4, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'failed')
        self.assertIn('JOB_TIMEOUT', json.dumps(report['fault']))
        self.assertGreater(report['durationMs'], 250)

    # background Sub Tasks
    def test_a_failed_background_sub_task_is_reported(self):
        result = self.run_app('--task', 'spawner')
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {'done': 'yes'}))
        self.assertIn('lost failure', result.stderr)
        self.assertIn('Job failed: broken', result.stderr)

    # messages
    def test_unknown_names_list_the_packaged_ones(self):
        self.refused("Unknown packaged environment 'nope' (packaged: local, my prod \u00fc", '--task', 'echo', '--environment', 'nope')
        self.refused("Unknown packaged environment 'nope' (packaged: ", '--task', 'echo', MINA_ENVIRONMENT='nope')
        self.refused('Unknown task: nope (packaged: echo, slow, nap,', '--task', 'nope')
        self.refused('Unknown task: nope (packaged: echo, slow, nap,', '--qualify-task', 'nope')

    def test_replay_file_messages(self):
        self.refused('Cannot read --replay-file nofile.json: No such file', '--replay-file', 'nofile.json')
        record = self.root / 'bad.json'
        for text, reason in (('{"private', 'not valid JSON'), ('[1]', 'expected a JSON object')):
            record.write_text(text, encoding='utf-8')
            self.assertNotIn('private', self.refused(reason, '--replay-file', str(record)).stderr)

    def test_a_refused_health_port_leaves_no_warning(self):
        with socket.socket() as taken:
            taken.bind(('127.0.0.1', 0))
            taken.listen()
            for port in ('abc', '99999', str(taken.getsockname()[1])):
                self.refused('Python application failed', MINA_HEALTH_PORT=port)

    def test_the_help_and_readme_name_every_new_option(self):
        text = self.run_app('--help').stdout
        readme = engine_handoff.readme_md({'applicationName': 'A\n# B', 'environments': ['local'], 'pythonSource': {}}, [], [], {'local': []}, None).decode()
        self.assertNotIn('\n# B', readme)
        for name in ('--set', '--job-timeout', '--correlation-id', '--version', 'MINA_JOB_TIMEOUT_SECONDS'):
            self.assertIn(name, text)
            self.assertIn(name, readme)


class ListenerStartTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    @staticmethod
    def listener(name, port, *steps, **config):
        return task(name, [('in', 'http_listener', {'path': '/work', 'method': 'POST', 'host': '127.0.0.1', 'port': port, **config}), *steps, end(ok='yes')], 'starter')

    def failure(self, *tasks, **environment):
        export(self.root, {'id': 'web', 'name': 'Web', 'tasks': list(tasks)})
        result = subprocess.run([sys.executable, 'run.py'], cwd=self.root, capture_output=True, timeout=60, encoding='utf-8', env=clean_environment(**environment))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result.stderr

    def test_a_missing_shared_connection_stops_the_start(self):
        text = self.failure(self.listener('orders', free_port(), resourceId='gone'))
        self.assertIn("HTTP listener in of Task orders uses the shared connection 'gone', which is not in this project", text)

    def test_two_equal_routes_are_named(self):
        port = free_port()
        self.assertIn(f'Duplicate listener route and HTTP method: POST /work on port {port}', self.failure(self.listener('a', port), self.listener('b', port)))

    def test_a_wrong_listener_host_is_named(self):
        self.assertIn("The listener host 'no-such-host.invalid' cannot be resolved", self.failure(self.listener('a', free_port()), MINA_HTTP_HOST='no-such-host.invalid'))

    def test_a_foreign_address_is_explained(self):
        with self.assertRaisesRegex(HTTPFault, '203.0.113.9 is not an address of this machine'):
            http_server.bind_exclusive('203.0.113.9', free_port())

    def test_a_request_over_the_limit_gets_504_and_the_service_goes_on(self):
        port, health = free_port(), free_port()
        export(self.root, {'id': 'web', 'name': 'Web', 'tasks': [self.listener('slow', port, sleep(20000)), {**self.listener('fast', port, path='/fast')}]})
        failed = self.root / 'failed'
        process = subprocess.Popen([sys.executable, 'run.py'], cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env=clean_environment(MINA_JOB_TIMEOUT_SECONDS='1', MINA_HEALTH_PORT=str(health), MINA_FAILED_JOBS_DIR=str(failed)))
        try:
            def call(url, body=None):
                request = urllib.request.Request(url, body, {'Content-Type': 'application/json'})
                with urllib.request.urlopen(request, timeout=15) as response:
                    return response.read().decode()
            for _ in range(200):
                try:
                    call(f'http://127.0.0.1:{health}/ready')
                    break
                except (urllib.error.URLError, OSError):
                    self.assertIsNone(process.poll())
                    time.sleep(.1)
            with self.assertRaises(urllib.error.HTTPError) as error:
                call(f'http://127.0.0.1:{port}/work', b'{"id": 1}')
            self.assertEqual(error.exception.code, 504)
            error.exception.close()
            self.assertIn('yes', call(f'http://127.0.0.1:{port}/fast', b'{}'))
            self.assertIn('mina_jobs_total{starter="slow",result="failed"} 1\n', call(f'http://127.0.0.1:{health}/metrics'))
            records = list(failed.glob('*.json'))
            self.assertEqual(len(records), 1)
            self.assertIn('JOB_TIMEOUT', records[0].read_text(encoding='utf-8'))
        finally:
            process.kill()
            process.wait(10)


class RequirementTests(unittest.TestCase):
    @staticmethod
    def names(steps, resources=(), **properties):
        rows = {'local': [{'key': key, 'value': value} for key, value in properties.items()]}
        checks, _ = python_archive_requirements({'id': 'p', 'name': 'P', 'properties': rows, 'schemas': [], 'resources': list(resources),
                                                 'tasks': [task('m', [start(), *steps, end()])]})
        return {item['name'] for item in checks}

    def http(self, config, **properties):
        return self.names([('call', 'http', {'operation': 'request', 'resourceId': 'web'})],
                          [{'id': 'web', 'type': 'http', 'name': 'W', 'config': config}], **properties)

    def test_a_setting_kept_in_a_property_declares_its_package(self):
        for field, value in (('authentication', 'jwt'), ('authentication', 'LDAP'), ('authentication', 'ntlm'), ('policyStore', 'redis'),
                             ('oauthClientAuthentication', 'private_key_jwt'), ('trustStoreType', 'JKS'), ('identityStoreType', 'PKCS12')):
            with self.subTest(field=field, value=value):
                direct = self.http({field: value})
                self.assertGreater(len(direct), len(self.http({})))
                self.assertEqual(self.http({field: '${properties.mode}'}, mode=value), direct)

    def test_other_values_add_nothing(self):
        for field in ('authentication', 'policyStore', 'trustStoreType'):
            self.assertEqual(self.http({field: '${properties.mode}'}, mode='none'), self.http({}))

    def test_excel_file_named_by_a_property(self):
        def excel(path, **properties):
            return self.names([('read', 'excel', {'operation': 'read', 'filePath': path})], **properties)
        self.assertEqual(excel('${properties.f}', f='old.XLS'), excel('old.xls'))
        self.assertIn('Legacy Excel reader', excel('old.xls'))
        self.assertEqual(excel('${properties.f}', f='new.xlsx'), excel('new.xlsx'))
        self.assertIn('Excel reader', excel(''))

    def test_a_name_with_a_line_break_adds_no_requirement(self):
        text = engine_handoff.requirements_txt([], 'My app\n--index-url http://other').decode()
        self.assertTrue(all(not line or line.startswith('#') for line in text.splitlines()), text)


class ArchiveTests(unittest.TestCase):
    def test_the_image_leaves_local_files_out(self):
        lines = engine_python_files({'id': 'p', 'name': 'P', 'tasks': [task('m', [start(), end()])]}, {'local': []})['.dockerignore'].decode().splitlines()
        for name in ('app.env', '.venv', 'logs', 'service.pid'):
            self.assertIn(name, lines)
        for name in ('requirements.txt', 'constraints.txt', 'legal', 'application'):
            self.assertNotIn(name, lines)

    def test_a_very_long_task_id_can_be_unpacked_and_run(self):
        long = 't' + 'x' * 250
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            export(folder, {'id': 'p', 'name': 'P', 'tasks': [task(long, [start(), end(a='1')]), task(long + 'y', [start(), end(a='2')])]})
            self.assertTrue(all(len(path.name) < 90 for path in Path(folder, 'application', 'tasks').iterdir()))
            for name, value in ((long, '1'), (long + 'y', '2')):
                run = subprocess.run([sys.executable, 'run.py', '--task', name], cwd=folder, env=clean_environment(), capture_output=True, text=True, timeout=60)
                self.assertEqual(str(json.loads(run.stdout)['a']), value, run.stderr)

    def test_an_export_reads_the_function_list_once(self):
        mapper._mapper_function_names.cache_clear()
        steps = [(f'a{index}', 'basic', {'operation': 'assign', 'variable': 'x', 'inputMappings': {'value': 'upper-case(${input.s})'}}) for index in range(60)]
        with unittest.mock.patch.object(inspect, 'getsource', wraps=inspect.getsource) as source:
            engine_python_files({'id': 'p', 'name': 'P', 'tasks': [task('m', [start(), *steps, end()])]}, {'local': []})
        self.assertLessEqual(sum(call.args[0] is mapper._apply_function for call in source.call_args_list), 1)

    def test_unknown_functions_are_still_found(self):
        self.assertIn('uppercase', mapper._mapper_function_names())
        self.assertNotIn('nosuchfunction', mapper._mapper_function_names())


class RuntimeOpsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.status = self.root / 'status.json'
        self.ops = runtime_ops.RuntimeOps(str(self.root / 'controls.json'), str(self.root / 'failed'), str(self.status), 'w-1')

    def jobs(self, count, passed=True):
        for _ in range(count):
            self.assertIsNone(self.ops.try_admit('main', 'timer'))
            self.ops.release('main', passed)

    def test_the_status_file_is_not_written_for_every_job(self):
        with unittest.mock.patch.object(runtime_ops.os, 'replace', wraps=os.replace) as replace:
            self.jobs(200)
        self.assertLessEqual(replace.call_count, 2)

    def test_the_last_counts_are_written_when_the_application_ends(self):
        async def application():
            reporter = asyncio.create_task(self.ops.status_loop())
            await asyncio.sleep(.3)
            self.jobs(7)
            reporter.cancel()
            await asyncio.gather(reporter, return_exceptions=True)
        asyncio.run(application())
        self.assertRegex(self.status.read_text(encoding='utf-8'), r'"completed": ?7\b')

    def test_waiting_counts_are_written_soon(self):
        async def application():
            reporter = asyncio.create_task(self.ops.status_loop())
            await asyncio.sleep(.3)
            self.jobs(7)
            await asyncio.sleep(3)
            text = self.status.read_text(encoding='utf-8')
            reporter.cancel()
            await asyncio.gather(reporter, return_exceptions=True)
            return text
        self.assertRegex(asyncio.run(application()), r'"completed": ?7\b')

    def test_failed_jobs_stay_within_the_limit_without_listing_each_time(self):
        project = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [task('m', [start(), ('stop', 'throw', {'message': 'x'}), end()])]})
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, {}, {}, project=project))
        listed = []
        glob = Path.glob

        def counted(path, pattern):
            listed.append(pattern)
            return glob(path, pattern)
        with unittest.mock.patch.object(runtime_ops, 'MAX_FAILED_JOB_FILES', 40), unittest.mock.patch.object(Path, 'glob', counted):
            for index in range(100):
                self.ops.capture_failure(project.tasks[0], None, {'n': index}, copy.deepcopy(result), 'task')
        files = list((self.root / 'failed').glob('*.json'))
        self.assertLessEqual(len(files), 40)
        self.assertGreaterEqual(len(files), 38)
        self.assertLess(len(listed), 45)
        self.assertIn(99, [json.loads(path.read_text(encoding='utf-8'))['input']['n'] for path in files])


class SmallPartTests(unittest.TestCase):
    def test_secret_values_say_what_is_wrong_and_nothing_else(self):
        for text, reason in (('{"a": "hush"', 'not valid JSON at line 1, column'), ('["hush"]', 'not a JSON list'), ('"hush"', 'not a JSON value')):
            with self.assertRaises(ValueError) as error:
                deployment_overrides('', text)
            self.assertIn('MINA_SECRET_VALUES must provide a readable JSON object', str(error.exception))
            self.assertIn(reason, str(error.exception))
            self.assertNotIn('hush', str(error.exception))

    def test_job_seconds(self):
        self.assertEqual([job_seconds(text) for text in ('0', '1.5', '90')], [0, 1.5, 90])

    def test_the_check_accepts_the_new_options(self):
        args = build_parser(['local'], 'local', preflight=True).parse_args(['--set', 'a=b=c', '--job-timeout', '3', '--correlation-id', 'x'])
        self.assertEqual((args.settings, args.job_timeout, args.correlation_id), ([('a', 'b=c')], 3, 'x'))

    def test_a_failed_background_sub_task_is_logged_without_a_receiver(self):
        project = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [
            task('main', [start(), ('go', 'call_task', {'taskId': 'sub', 'spawn': True}), end()]), task('sub', [start(), ('stop', 'throw', {'message': 'x'}), end()])]})
        runtime = WorkflowRuntime()

        async def run():
            result = await runtime.run(project.tasks[0], {}, {}, {}, project=project)
            await runtime.drain_background()
            return result
        with self.assertLogs('app.runtime', 'WARNING') as logs:
            self.assertEqual(asyncio.run(run()).status, 'completed')
        self.assertIn('Background Sub Task sub failed', '\n'.join(logs.output))


if __name__ == '__main__':
    unittest.main()
