"""Single Python packaging surface, including compatibility entry points."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from app.raw_python import engine_python_files, raw_python_files, raw_python_requirements


class UnifiedExportTests(unittest.TestCase):
    def test_memory_and_live_messaging_requirements_match_runtime_dispatch(self):
        def dependencies(kind, *modes):
            project = dict(resources=[dict(type=kind, config={'mode': mode}) for mode in modes],
                           tasks=[dict(activities=[dict(type=kind, config={})])])
            return {item['name'] for item in raw_python_requirements(project)[0]}

        for kind, client in [('pubsub', 'Google Pub/Sub client'), ('kafka', 'Kafka client'),
                             ('jms', 'Java vendor bridge'), ('ems', 'Java vendor bridge')]:
            with self.subTest(kind=kind):
                self.assertNotIn(client, dependencies(kind, 'memory'))
                self.assertIn(client, dependencies(kind, 'memory', 'external'))
                self.assertIn(client, dependencies(kind, 'mock'))
        self.assertNotIn('Java vendor bridge', dependencies('sap', 'mock'))
        self.assertIn('Java vendor bridge', dependencies('sap', 'memory'))

    def test_preflight_uses_configured_bridge_java_and_masks_expanded_paths(self):
        self.invoke('-c', """
from application import diagnostics as d
import os, sys, json
d.CHECKS = [{'name':'Bridge', 'java': True, 'modules':[]}]
d.EXTERNAL_FILES = ['$QA_ARTIFACT']
os.environ['QA_ARTIFACT'] = sys.executable
os.environ['MINA_JAVA'] = sys.executable
os.environ['PATH'] = ''
report = d.check_runtime('qa')
assert report['ready'], report
assert report['checks'][-1]['found'] == '$QA_ARTIFACT'
os.environ['MINA_JAVA'] = 'missing-qa-runtime'
assert not d.check_runtime('qa')['ready']
""")

    @classmethod
    def setUpClass(cls):
        root = tempfile.TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.directory = Path(root.name)
        project = dict(id='test', name='Test', resources=[
            dict(id='foo.bar', name='Client', type='http', config={
                'auth': {'password': ''}, 'members': [{'token': ''}], 'headers': {'x.test': ''}})], tasks=[
            dict(id='echo', name='Echo', kind='starter', activities=[
                dict(id='s', type='start', name='Start', config={}),
                dict(id='e', type='end', name='End', config={})],
                transitions=[dict(id='se', source='s', target='e')])])
        profiles = {'qa': [dict(key='QA_NUMBER', value=2, data_type='integer'),
                           dict(key='QA_BOOL', value=False, data_type='boolean'),
                           dict(key='rate', value=1.5, data_type='number'),
                           dict(key='QA_JSON', value={}, data_type='json')]}
        profiles['dev'] = [dict(key='OTHER', value='second')]
        for name, body in raw_python_files(project, profiles).items():
            file = cls.directory / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(body)

    def invoke(self, *arguments, code=0):
        env = {**os.environ, 'MINA_SECRET_VALUES': '', 'MINA_SECRET_FILE': '',
               'MINA_ENVIRONMENT': 'qa', 'QA_NUMBER': '8', 'QA_BOOL': 'true', 'QA_JSON': '[1,2]'}
        result = subprocess.run([sys.executable, '-E', *arguments], cwd=self.directory, timeout=30,
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def test_null_payload_is_distinct_from_omitted_input(self):
        self.assertIsNone(json.loads(self.invoke('run.py', '--task', 'echo', '--input', 'null', '--raw-output')))
        self.assertEqual(json.loads(self.invoke('run.py', '--task', 'echo', '--raw-output')), {})

    def test_selected_environment_and_nested_resource_overrides(self):
        self.invoke('-c', """
import asyncio, json, os
from application.config import environment
from application.registry import TASKS
from application.main import run_task
os.environ['MINA_ENVIRONMENT'] = 'dev'
assert environment()[0]['OTHER'] == 'second'
assert environment('qa')[0]['QA_NUMBER'] == 8
os.environ['MINA_ENVIRONMENT'] = 'missing'
for fn in (run_task, TASKS['echo']):
    try: asyncio.run(fn('echo') if fn is run_task else fn())
    except ValueError: pass
    else: raise AssertionError('ignored environment')
assert asyncio.run(run_task('echo', environment_name='dev')) == {}
""")

    def test_nested_resource_secrets_are_applied_without_mutating_defaults(self):
        self.invoke('-c', """
import json, os
from application.config import environment, RESOURCES
prefix='resources.foo.bar.config.'
os.environ[prefix+'auth.password']='old'
os.environ['MINA_SECRET_VALUES']=json.dumps({prefix+'auth.password':'new',prefix+'members[0].token':'sample',prefix+'headers.x.test':'value'})
cfg=environment()[1]['foo.bar'].config
assert cfg['auth']['password']=='new'
assert cfg['members'][0]['token']=='sample'
assert cfg['headers']['x.test']=='value'
assert RESOURCES['foo.bar'].config['auth']['password']==''
""")

    def test_invalid_typed_override_fails_preflight_without_leaking_value(self):
        self.invoke('-c', """
import os
from application.diagnostics import check_runtime
os.environ['QA_NUMBER']='bad-private-input'
report=check_runtime('qa')
assert not report['ready'] and 'QA_NUMBER' in str(report)
assert 'bad-private-input' not in str(report)
assert check_runtime('dev')['ready']
""")

    def test_deployment_worker_reads_bom_and_uses_engine_property_types(self):
        from unittest.mock import patch
        from app.models import Project
        from run_deployment import apply_deployment_values
        project = Project(id='types', name='Types', properties={'qa': [
            dict(key='enabled', data_type='boolean', value=True),
            dict(key='count', data_type='integer', value=0),
            dict(key='data', data_type='json', value={})]})
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'settings.json'
            path.write_text(json.dumps({'enabled': 'false', 'count': '3', 'data': '[1,2]'}), encoding='utf-8-sig')
            with patch.dict(os.environ, {'MINA_SECRET_FILE': str(path), 'MINA_SECRET_VALUES': '{"count":"7"}'}):
                apply_deployment_values(project, 'qa')
                values = {v.key: v.value for v in project.properties['qa']}
                self.assertIs(values['enabled'], False)
                self.assertEqual((values['count'], values['data']), (7, [1, 2]))
                os.environ['MINA_SECRET_VALUES'] = '{"enabled":"private-marker"}'
                with self.assertRaises(ValueError) as error:
                    apply_deployment_values(project, 'qa')
                self.assertEqual(str(error.exception), 'Invalid boolean override for property enabled')

    def test_native_and_text_override_validation_matches_preflight(self):
        self.invoke('-c', """
import json, os
from application.config import environment
from application.diagnostics import check_runtime

for key, invalid in [
    ('QA_NUMBER', [False, 1.5, {}, [], None, '', 'bad-private-input']),
    ('rate', [True, {}, 'NaN', '1e999', None]),
    ('QA_BOOL', ['offf', 2, [], None]),
    ('QA_JSON', ['{"bad":NaN}', [float('inf')]]),
]:
    for value in invalid:
        os.environ['MINA_SECRET_VALUES'] = json.dumps({key: value})
        report = check_runtime('qa')
        assert not report['ready'] and key in str(report), (key, report)
        assert 'bad-private-input' not in str(report)
        assert check_runtime('dev')['ready']
        try:
            environment('qa')
        except ValueError as error:
            assert key in str(error) and 'bad-private-input' not in str(error)
        else:
            raise AssertionError(key)

for flag, expected in [(' Yes ', True), (1, True), (0, False), ('off', False), (False, False)]:
    os.environ['MINA_SECRET_VALUES'] = json.dumps({'QA_NUMBER': 0, 'rate': '1.25', 'QA_BOOL': flag, 'QA_JSON': [None, False]})
    assert check_runtime('qa')['ready']
    values, _ = environment()
    assert type(values['QA_NUMBER']) is int and values['QA_NUMBER'] == 0
    assert values['rate'] == 1.25 and values['QA_BOOL'] is expected and values['QA_JSON'] == [None, False]
""")

    def test_public_entrypoints_and_typed_overrides(self):
        self.assertIs(raw_python_files, engine_python_files)
        self.invoke('-c', """
import asyncio
from application.capabilities import CAPABILITIES
from application.config import environment, PROFILES
from application.registry import TASKS, STARTERS
from application.main import run_task, _run_starter_jobs
assert 'structural' in CAPABILITIES
assert STARTERS == ['echo']
assert set(PROFILES) == {'qa','dev'}
try: environment('missing')
except ValueError: pass
else: raise AssertionError('unexpected profile')
assert {k:v for k,v in environment('qa')[0].items() if k.startswith('QA_')} == {'QA_NUMBER':8, 'QA_BOOL':True, 'QA_JSON':[1,2]}
async def check():
    for value in (None, 0, False, '', [], [1,2], {'result':[3]}):
        output = await TASKS['echo'](value)
        assert type(output) is type(value) and output == value, output
        assert await run_task('echo', value) == (value if isinstance(value,dict) else {'result':value})
    cleaned = []
    async def wait():
        try: await asyncio.Event().wait()
        finally: cleaned.append(True)
    async def fail():
        raise ValueError('stop')
    try: await _run_starter_jobs([wait(), fail()])
    except ValueError: pass
    assert cleaned
asyncio.run(check())
""")

    def test_deployment_overrides_match_preflight_even_without_external_files(self):
        self.invoke('-c', """
import os
from pathlib import Path
from application.config import deployment_overrides, environment
from application.diagnostics import check_runtime
path=Path('overrides.json')
path.write_text('{"QA_NUMBER": 12, "QA_BOOL": false}',encoding='utf-8-sig')
os.environ['MINA_SECRET_FILE']=str(path)
os.environ['MINA_SECRET_VALUES']='{"QA_NUMBER": 14}'
assert deployment_overrides(str(path),os.environ['MINA_SECRET_VALUES'])['QA_NUMBER']==14
values,_=environment('qa')
assert values['QA_NUMBER']==14 and values['QA_BOOL'] is False
for bad in ('[["QA_NUMBER", 16]]', '{"test":"sensitive"'):
    os.environ['MINA_SECRET_VALUES']=bad
    report=check_runtime('qa')
    assert not report['ready'] and 'sensitive' not in str(report)
    try: environment('qa')
    except ValueError as e: assert str(e).startswith('MINA_SECRET_VALUES must provide a readable JSON object') and 'sensitive' not in str(e)
    else: raise AssertionError('non-object override accepted')
""")

    def test_exported_listener_backoff_and_shutdown(self):
        self.invoke('-c', """
import asyncio
from types import SimpleNamespace
from unittest.mock import patch
from application import main as m
async def check():
    project = m.prepare('qa')
    task = project.tasks[0]
    event = SimpleNamespace(type='sap', id='s', name='Inbound',
        config={'operation':'idoc_listener', 'messagingSource':'Kafka', 'maxConcurrentIdocs':8})
    released, delays = [], []
    async def receive(event, ctx):
        token = m.RUNTIME.register_acknowledgement('kafka', 'record', release=lambda: released.append(1))
        delivery = {'received': True, 'ackId': token}
        m.RUNTIME.track_delivery(ctx['_deliveryScope'], delivery, managed=True)
        return delivery
    async def failed(*args, **kwargs):
        return SimpleNamespace(status='failed', logs=[])
    async def sleep(delay):
        assert not m.RUNTIME.acknowledgements
        delays.append(delay)
        if len(delays) == 2: raise asyncio.CancelledError()
    with patch.object(m.RUNTIME, 'execute_with_policy', receive), patch.object(m.RUNTIME, 'run', failed), patch.object(asyncio,'sleep',sleep):
        try: await m._receive_forever(project, task, event, 'qa')
        except asyncio.CancelledError: pass
    assert delays == [1,2] and released == [1,1], (delays,released)
    async def fail(*args, **kwargs): raise ValueError('controlled')
    job = asyncio.create_task(asyncio.Event().wait())
    m.RUNTIME._detached_runs.add(job)
    job.add_done_callback(m.RUNTIME._detached_runs.discard)
    with patch.object(m,'run_task',fail):
        try: await m._run_cli_task('echo', {}, 'qa')
        except ValueError: pass
    assert job.cancelled() and not m.RUNTIME._detached_runs
asyncio.run(check())
""")

    def test_exported_rfc_listener_answers_callers_in_parallel_without_pausing_after_a_failure(self):
        self.invoke('-c', """
import asyncio, sys
from types import SimpleNamespace
from unittest.mock import patch
from application import main as m
async def check():
    project = m.prepare('qa')
    event = SimpleNamespace(type='sap', id='s', name='Price',
        config={'operation':'rfc_bapi_listener', 'functionName':'Z_PRICE', 'maximumConnections':4})
    calls, active, peak, answers = 0, 0, 0, []
    finished = asyncio.Event()
    async def receive(event, ctx):
        nonlocal calls
        calls += 1
        if calls > 12: await asyncio.Event().wait()
        return {'received': True, '_sapDeliveryId': str(calls), '_sapListenerKey': 'l', 'invocationProtocol': 'tRFC'}
    async def run(*args, **kwargs):
        nonlocal active, peak
        active += 1; peak = max(peak, active)
        await asyncio.sleep(.02)
        active -= 1
        return SimpleNamespace(status='failed', logs=[])
    def answer(key, delivery, success):
        answers.append(success)
        if len(answers) == 12: finished.set()
    with patch.object(m.RUNTIME, 'execute_with_policy', receive), patch.object(m.RUNTIME, 'run', run), \\
         patch.object(m, '_record', lambda result: None), patch.object(m.OPS, 'capture_failure', lambda *a: None), \\
         patch.dict(sys.modules, {'application.engine.sap': SimpleNamespace(sap_adapter=SimpleNamespace(acknowledge_idoc=answer, stop_listener=lambda cfg: None))}):
        job = asyncio.create_task(m._receive_forever(project, project.tasks[0], event, 'qa'))
        await asyncio.wait_for(finished.wait(), 1)
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
    assert peak == 4 and answers == [False] * 12, (peak, answers)
asyncio.run(check())
""")

    def test_raw_cli_and_qualification_gate(self):
        self.assertEqual(json.loads(self.invoke('run.py','--task','echo','--input','[2,3]','--raw-output')), [2,3])
        report = json.loads(self.invoke('run.py','--qualify-task','echo','--iterations','6',
                                        '--concurrency','2','--max-p95-ms','0.0000001',code=3))
        self.assertEqual(report['successes'],6)
        self.assertFalse(report['passed'])
        self.assertIn('p95',report['thresholdFailures'][0])
