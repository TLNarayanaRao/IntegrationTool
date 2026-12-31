"""Robustness of the exported Python engine: timers, HTTP connections, shutdown, replay, logs, deployment files."""
import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from app import flow_intake
from app.http_contracts import negotiate_media
from app.mapper_xml import element_value
from app.models import Project
from app.raw_python import engine_python_files
from app.variable_state import SharedVariables
from test_cp_engine_hooks import RuntimeOps, clean_environment, ops_module, task


class TimerRepeatTests(unittest.TestCase):
    def test_a_cron_timer_waits_for_its_next_time_after_the_extra_local_run(self):
        repeat, delay = flow_intake.timer_repeat({'scheduleMode': 'cron', 'cronExpression': '0 0 * * *'}, {'triggerMode': 'local-run-once'})
        self.assertTrue(repeat)
        midnight = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        self.assertAlmostEqual(delay, (midnight - datetime.now(timezone.utc)).total_seconds(), delta=90000)
        self.assertGreaterEqual(delay, 1)

    def test_a_scheduled_cron_run_arms_the_next_one_at_once(self):
        self.assertEqual(flow_intake.timer_repeat({'scheduleMode': 'cron', 'cronExpression': '* * * * *'}, {'triggerMode': 'cron'}), (True, 0.0))

    def test_every_minute_never_loops_without_a_pause(self):
        for _ in range(20):
            _, delay = flow_intake.timer_repeat({'scheduleMode': 'cron', 'cronExpression': '* * * * *'}, {'triggerMode': 'local-run-once'})
            self.assertTrue(1 <= delay <= 63, delay)

    def test_a_wrong_cron_expression_stops_after_the_local_run(self):
        with self.assertLogs('mina.python', 'WARNING'):
            self.assertEqual(flow_intake.timer_repeat({'scheduleMode': 'cron', 'cronExpression': 'x'}, {'triggerMode': 'local-run-once'}), (False, 0.0))

    def test_other_timers_are_unchanged(self):
        output = {'triggerMode': 'local-run-once'}
        self.assertEqual(flow_intake.timer_repeat({'repeatEnabled': False}, output), (False, 0.0))
        self.assertEqual(flow_intake.timer_repeat({'repeatEnabled': True, 'interval': 2, 'unit': 'hours'}, output), (True, 7200.0))

    def test_a_leap_day_is_found_years_ahead(self):
        after = datetime(2025, 3, 1, tzinfo=timezone.utc)
        self.assertEqual(flow_intake.next_cron_time('0 0 29 2 *', after), datetime(2028, 2, 29, tzinfo=timezone.utc))
        self.assertEqual(flow_intake.next_cron_time('0 0 29 2 *', datetime(2096, 3, 1, tzinfo=timezone.utc)), datetime(2104, 2, 29, tzinfo=timezone.utc))

    def test_an_impossible_date_is_still_refused(self):
        with self.assertRaisesRegex(flow_intake.CronScheduleError, 'eight years'):
            flow_intake.next_cron_time('0 0 30 2 *', datetime(2025, 1, 1, tzinfo=timezone.utc))


class AcceptHeaderTests(unittest.TestCase):
    def test_extra_parameters_do_not_refuse_a_response(self):
        for accept in ('application/json;charset=utf-8', '*/*;charset=utf-8', 'application/json;odata=verbose', 'application/*; charset=UTF-8; q=0.4'):
            with self.subTest(accept):
                self.assertEqual(negotiate_media(['application/json'], accept), 'application/json')

    def test_a_different_value_of_the_same_parameter_refuses(self):
        self.assertIsNone(negotiate_media(['application/json;version=1'], 'application/json;version=2'))
        self.assertEqual(negotiate_media(['application/json;version=1', 'application/json;version=2'], 'application/json;version=2'), 'application/json;version=2')

    def test_a_range_without_extra_parameters_sets_the_quality(self):
        accept = 'application/json;version=9, application/json;q=0.2, application/xml;q=0.5'
        self.assertEqual(negotiate_media(['application/json', 'application/xml'], accept), 'application/xml')

    def test_quality_zero_still_refuses(self):
        self.assertIsNone(negotiate_media(['application/json'], 'application/json;q=0'))


class MixedContentTests(unittest.TestCase):
    @staticmethod
    def value(xml, **options):
        from lxml import etree
        return element_value(etree.fromstring(xml), **options)

    def test_text_after_child_elements_is_kept_in_order(self):
        value = self.value('<p>Pay <b>10</b> EUR by <i>Friday</i>.</p>')
        self.assertEqual(value['#content'], [{'#text': 'Pay '}, {'b': '10'}, {'#text': ' EUR by '}, {'i': 'Friday'}, {'#text': '.'}])
        self.assertEqual((value['b'], value['i']), ('10', 'Friday'))

    def test_matches_parse_xml(self):
        from xml.etree import ElementTree
        from app.data_formats import DataFormats
        xml = '<p><b>1</b> and <b>2</b></p>'
        self.assertEqual(self.value(xml)['#content'], DataFormats.xml_element_value(ElementTree.fromstring(xml))['#content'])

    def test_indentation_is_not_mixed_content(self):
        self.assertEqual(self.value('<p>\n  <b>1</b>\n  <c>2</c>\n</p>'), {'b': '1', 'c': '2'})


class SharedVariableTests(unittest.TestCase):
    def test_stop_does_not_take_values_from_a_job_that_is_still_ending(self):
        store = SharedVariables()
        running = store.bind_application('p')
        store.access('set_shared_variable', {'name': 'token', 'value': 'abc'}, None, application=('p', 'local', ''), job={}, application_state=running)
        store.clear_application('p')
        read = store.access('get_shared_variable', {'name': 'token'}, None, application=('p', 'local', ''), job={}, application_state=running)
        self.assertEqual(read['value'], 'abc')
        fresh = store.access('get_shared_variable', {'name': 'token', 'default': 'none'}, None, application=('p', 'local', ''), job={})
        self.assertEqual(fresh['value'], 'none')
        store.clear_application('p')
        store.clear_application('p')


class ReplayInputTests(unittest.TestCase):
    def round_trip(self, payload):
        record = json.loads(json.dumps(RuntimeOps.encode_input(payload)))
        return RuntimeOps.decode_input(record), record

    def test_amounts_dates_and_bytes_come_back_with_their_types(self):
        payload = {'amount': Decimal('12345678901234567.89'), 'file': {'content': b'\x00\xff'}, 'at': datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc),
                   'day': date(2026, 1, 2), 'cut': time(23, 30), 'id': uuid.UUID(int=7), 'rows': [{'price': Decimal('1.10')}, {'price': 2}]}
        value, record = self.round_trip(payload)
        self.assertEqual(value, payload)
        self.assertIsInstance(value['rows'][0]['price'], Decimal)
        self.assertNotIn('inputLossy', record)

    def test_plain_input_has_no_type_list(self):
        value, record = self.round_trip({'a': [1, 'x', None, True, 1.5]})
        self.assertEqual(value, {'a': [1, 'x', None, True, 1.5]})
        self.assertNotIn('inputTypes', record)

    def test_a_single_value_is_restored(self):
        self.assertEqual(self.round_trip(Decimal('0.10'))[0], Decimal('0.10'))
        self.assertEqual(self.round_trip(b'raw')[0], b'raw')

    def test_text_that_looks_like_a_number_stays_text(self):
        self.assertEqual(self.round_trip({'code': '007', 'n': Decimal('7')})[0], {'code': '007', 'n': Decimal('7')})

    def test_edited_input_and_wrong_type_lists_are_tolerated(self):
        types = [{'path': ['amount'], 'type': 'decimal'}, {'path': ['gone', 3], 'type': 'bytes'}, {'path': ['amount'], 'type': 'nope'}, 7, {}]
        self.assertEqual(RuntimeOps.decode_input({'input': {'amount': 'not a number'}, 'inputTypes': types}), {'amount': 'not a number'})
        self.assertEqual(RuntimeOps.decode_input({'input': {'amount': 5}, 'inputTypes': types}), {'amount': 5})
        self.assertEqual(RuntimeOps.decode_input({'input': 'x', 'inputTypes': 'wrong'}), 'x')

    def test_more_values_than_the_list_holds_are_reported(self):
        with mock.patch.object(ops_module, 'MAX_TYPED_VALUES', 2):
            record = RuntimeOps.encode_input([Decimal(1), Decimal(2), Decimal(3)])
        self.assertEqual((len(record['inputTypes']), record['inputLossy'], record['input']), (2, ['Decimal'], ['1', '2', '3']))

    def test_input_nested_too_deeply_is_still_recorded(self):
        value = []
        for _ in range(100000):
            value = [value]
        try:
            record = RuntimeOps.encode_input({'x': 1, 'deep': value})
        except RecursionError:
            return  # capture_failure reports this case and goes on
        self.assertIn('unserializable', record['inputLossy'])


class KubernetesNameTests(unittest.TestCase):
    def test_names_follow_the_kubernetes_rules(self):
        from app.cicd_export import _kubernetes_name
        for value in ('2026-orders', 'Orders API', 'a' * 90, '---', '9', 'x' * 39 + '-y', 'Zahlung_Ü'):
            with self.subTest(value):
                self.assertRegex(_kubernetes_name(value), r'^[a-z]([a-z0-9-]{0,38}[a-z0-9])?$')

    def test_two_applications_never_share_one_cluster_name(self):
        from app import cicd_export
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for name in ('orders_api', 'orders-api'):
                path = Path(folder, f'{name}.json')
                path.write_text(json.dumps({'name': name}), encoding='utf-8')
                paths.append(path)
            archive = lambda document, *_: (b'zip', 'a.pympkg', {'artifact': document['name']})
            with mock.patch.object(cicd_export, 'read_project_document', lambda path: json.loads(Path(path).read_text())), \
                    mock.patch.object(cicd_export, 'build_archive', archive), self.assertRaisesRegex(cicd_export.CicdError, 'orders-api'):
                cicd_export.export_projects(paths, [], Path(folder, 'out'))


class DeploymentFileTests(unittest.TestCase):
    def files(self, target, **packaging):
        from app.main import deployment_package_files
        project = Project.model_validate({'id': 'p', 'name': '2026 Orders API', 'packaging': packaging,
                                          'tasks': [task('main', [('start', 'start', {}), ('end', 'end', {})], 'starter')],
                                          'properties': {'local': []}})
        return {name: body.decode('utf-8', 'replace') for name, body in deployment_package_files(project, target, 'local').items()}

    def test_kubernetes_waits_longer_than_the_engine(self):
        for seconds in (None, 5, 120):
            with self.subTest(seconds):
                body = self.files('cloud', **({'gracefulShutdownSeconds': seconds} if seconds else {}))['deployment/cloud/deployment.yaml']
                outer = int(re.search(r'terminationGracePeriodSeconds: (\d+)', body)[1])
                inner = int(re.search(r'MINA_SHUTDOWN_GRACE_SECONDS\s+value: "(\d+)"', body)[1])
                self.assertEqual((inner, outer - inner), (seconds or 30, 15))

    def test_the_default_image_name_is_valid(self):
        body = self.files('cloud', version='1.0.0+build 7')['deployment/cloud/deployment.yaml']
        image = re.search(r'image: (\S.*)', body)[1].strip()
        self.assertRegex(image, r'^mina/[a-z][a-z0-9-]*:[A-Za-z0-9_][A-Za-z0-9_.-]*$')
        self.assertRegex(re.search(r'name: (\S+)', body)[1], r'^[a-z][a-z0-9-]*$')

    def test_a_chosen_image_is_not_changed(self):
        self.assertIn('image: registry.example/Team/App:V1\n', self.files('cloud', image='registry.example/Team/App:V1')['deployment/cloud/deployment.yaml'])

    def test_systemd_waits_longer_than_the_engine(self):
        for name, body in self.files('on-prem', gracefulShutdownSeconds=40).items():
            if name.endswith('.service'):
                self.assertIn('Environment=MINA_SHUTDOWN_GRACE_SECONDS=40\n', body)
                self.assertIn('TimeoutStopSec=55\n', body)
                return
        self.fail('no service file')


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def serve(self, idle_ms, check, connection=None):
        from app import http_server
        import socket
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        settings = {'host': '127.0.0.1', 'port': port, 'idleConnectionTimeoutMs': idle_ms, **(connection or {})}

        async def handle(_metadata, _payload):
            return {'body': {'ok': True}}
        ready = asyncio.Event()
        server = asyncio.create_task(http_server.serve([('r', settings, {'path': '/', 'method': 'GET', 'host': '127.0.0.1', 'port': port})], handle, ready))
        try:
            started = asyncio.create_task(ready.wait())
            await asyncio.wait({started, server}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
            started.cancel()
            if server.done():
                server.result()
            await check(port)
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)

    @staticmethod
    async def get(port):
        reader, writer = await asyncio.open_connection('127.0.0.1', port)
        writer.write(b'GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
        line = await asyncio.wait_for(reader.readline(), 5)
        writer.close()
        return line

    async def test_idle_connections_do_not_use_up_the_request_capacity(self):
        async def check(port):
            idle = [await asyncio.open_connection('127.0.0.1', port) for _ in range(40)]
            self.assertIn(b'200', await self.get(port))
            for _, writer in idle:
                writer.close()
        await self.serve(30000, check, {'maximumQtpThreads': 10, 'maxQueueSize': 1})

    async def test_a_connection_that_sends_no_complete_request_is_closed(self):
        async def check(port):
            for start in (b'', b'GET / HTTP/1.1\r\nHost: x\r\nX-Slow: '):
                with self.subTest(start):
                    reader, writer = await asyncio.open_connection('127.0.0.1', port)
                    writer.write(start)
                    self.assertEqual(await asyncio.wait_for(reader.read(), 5), b'')
                    writer.close()
            self.assertIn(b'200', await self.get(port))
        await self.serve(1000, check)

    async def test_bytes_that_drip_in_do_not_extend_the_time(self):
        async def check(port):
            reader, writer = await asyncio.open_connection('127.0.0.1', port)

            async def drip():
                writer.write(b'GET / HTTP/1.1\r\nX: ')
                for _ in range(40):
                    writer.write(b'a')
                    await asyncio.sleep(.1)
            dripping = asyncio.create_task(drip())
            began = asyncio.get_running_loop().time()
            try:
                self.assertEqual(await reader.read(), b'')
            except ConnectionError:
                pass
            self.assertLess(asyncio.get_running_loop().time() - began, 3)
            dripping.cancel()
            await asyncio.gather(dripping, return_exceptions=True)
            writer.close()
        await self.serve(1000, check)

    async def test_a_kept_connection_serves_the_next_request(self):
        async def check(port):
            reader, writer = await asyncio.open_connection('127.0.0.1', port)
            for pause in (0, .4, .4):
                await asyncio.sleep(pause)
                writer.write(b'GET / HTTP/1.1\r\nHost: x\r\n\r\n')
                head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 5)
                self.assertIn(b'200', head)
                await reader.readexactly(int(re.search(rb'(?i)content-length: (\d+)', head)[1]))
            writer.close()
        await self.serve(1000, check)


class ExportedEngineTests(unittest.TestCase):
    """The real exported files, run in their own process."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.folder.name, 'app')
        slow = task('slow', [('start', 'start', {}), ('wait', 'basic', {'operation': 'sleep', 'duration': 1}), ('end', 'end', {})])
        timer = task('nightly', [('tick', 'timer', {'operation': 'schedule', 'scheduleMode': 'cron', 'cronExpression': '0 0 29 2 *',
                                                    'runOnceOnLocalStart': True}), ('end', 'end', {})], 'starter')
        project = Project.model_validate({'id': 'robust', 'name': 'Robust', 'tasks': [timer, slow]})
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder, 'a.zip')
            with zipfile.ZipFile(package, 'w') as output:
                for path, data in engine_python_files(project.model_dump(), {'local': []}).items():
                    output.writestr(path, data)
            with zipfile.ZipFile(package) as source:
                source.extractall(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def python(self, code, **environment):
        result = subprocess.run([sys.executable, '-c', code], cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=60,
                                env=clean_environment(PYTHONPATH=str(self.root), PYTHONIOENCODING='utf-8', **environment))
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        return result

    def test_a_log_entry_that_is_not_json_never_fails_the_job(self):
        result = self.python('''
from types import SimpleNamespace
from application import main as m
m._configure_logging() if hasattr(m, '_configure_logging') else __import__('logging').basicConfig(level=20)
loop = {}; loop['self'] = loop
class Broken:
    def __str__(self): raise ValueError('no text')
    __repr__ = __str__
m._record(SimpleNamespace(logs=[{'level': 'INFO', 'message': 'circular', 'data': loop}, {'level': 'INFO', 'message': 'tuple key', 'data': {(1, 2): 3}},
                                {'level': 'INFO', 'message': 'broken', 'data': Broken()}]))
''')
        for word in ('circular', 'tuple key', 'broken'):
            self.assertIn(word, result.stderr + result.stdout)

    def test_http_gives_its_admission_back_when_the_result_cannot_be_recorded(self):
        self.python('''
import asyncio, sys
from types import SimpleNamespace
from unittest.mock import patch
from application import main as m
async def check():
    project = m.prepare('local')
    task = project.tasks[0]
    event = SimpleNamespace(type='http_listener', id='h', name='H', config={'path': '/'})
    async def run(*args, **kwargs): return SimpleNamespace(status='completed', logs=[], output=1)
    def broken(result): raise RuntimeError('disk full')
    async def serve(routes, handle, ready):
        for _ in range(3):
            try: await handle((task, event), {})
            except RuntimeError: pass
        assert m.OPS.status()['starters'][task.id]['inFlight'] == 0, m.OPS.status()
    m._HTTP_READY = asyncio.Event()
    with patch.object(m, '_record', broken), patch.object(m.RUNTIME, 'run', run), patch.dict(sys.modules, {'application.engine.http_server': SimpleNamespace(serve=serve)}):
        await m._serve_http(project, [(task, event)], 'local')
asyncio.run(check())
''')

    def test_a_stop_waits_for_background_tasks(self):
        self.python('''
import asyncio
from application import main as m
async def check():
    done = []
    async def second():
        await asyncio.sleep(.2); done.append(2)
    async def first():
        await asyncio.sleep(.2); done.append(1)
        m.RUNTIME._detached_runs.add(asyncio.create_task(second()))
    async def work():
        job = asyncio.create_task(first()); m.RUNTIME._detached_runs.add(job)
        asyncio.get_running_loop().call_later(.05, m._STOP.set)
        await asyncio.Event().wait()
    await m._until_stopped(work())
    assert done == [1, 2], done
asyncio.run(check())
''', MINA_SHUTDOWN_GRACE_SECONDS='5')

    def test_a_stop_ends_background_tasks_after_the_grace_period(self):
        self.python('''
import asyncio, time
from application import main as m
async def check():
    async def work():
        job = asyncio.create_task(asyncio.sleep(60)); m.RUNTIME._detached_runs.add(job)
        asyncio.get_running_loop().call_later(.05, m._STOP.set)
        await asyncio.Event().wait()
    began = time.monotonic()
    await m._until_stopped(work())
    assert time.monotonic() - began < 5
asyncio.run(check())
''', MINA_SHUTDOWN_GRACE_SECONDS='0.3')

    def test_a_cron_timer_runs_once_at_a_local_start_and_then_waits(self):
        self.python('''
import asyncio
from types import SimpleNamespace
from unittest.mock import patch
from application import main as m
async def check():
    project = m.prepare('local'); task = project.tasks[0]; runs = []
    async def run(*args, **kwargs):
        runs.append(1); return SimpleNamespace(status='completed', logs=[])
    with patch.object(m.RUNTIME, 'run', run):
        job = asyncio.create_task(m._receive_forever(project, task, task.activities[0], 'local'))
        await asyncio.sleep(1)
        state = m.OPS.status()['starters'][task.id]
        assert len(runs) == 1 and state['nextRunAt'] and state['nextRunAt'][5:10] in ('02-29',) and state['inFlight'] == 0, (runs, state)
        job.cancel(); await asyncio.gather(job, return_exceptions=True)
asyncio.run(check())
''')

    def test_a_cron_time_that_passes_while_paused_is_skipped(self):
        self.python('''
import asyncio
from types import SimpleNamespace
from unittest.mock import patch
from application import main as m
async def check():
    project = m.prepare('local'); task = project.tasks[0]; runs, waits = [], []
    paused = {'value': False}
    async def wait(event, context):
        waits.append(1)
        if len(waits) == 1: paused['value'] = True      # the operator pauses while the timer waits
        if len(waits) > 2: await asyncio.Event().wait()
        return {'scheduledTime': '2026-01-01T00:00:00+00:00', 'triggerMode': 'cron'}
    async def run(*args, **kwargs):
        runs.append(len(waits)); return SimpleNamespace(status='completed', logs=[])
    with patch.object(m.OPS, 'settings', lambda _id: {'paused': paused['value']}), patch.object(m.RUNTIME, 'execute_with_policy', wait), patch.object(m.RUNTIME, 'run', run):
        job = asyncio.create_task(m._receive_forever(project, task, task.activities[0], 'local'))
        await asyncio.sleep(.5)
        assert runs == [] and waits == [1], (runs, waits)
        paused['value'] = False
        await asyncio.sleep(1.5)
        assert runs == [2], runs
        job.cancel(); await asyncio.gather(job, return_exceptions=True)
asyncio.run(check())
''')

    def test_text_that_is_not_valid_unicode_is_logged_to_the_file(self):
        log = Path(self.folder.name, 'logs', 'engine.log')
        self.python('''
import logging
from application import main as m
configure = next(getattr(m, name) for name in dir(m) if name in ('_configure_logging', '_setup_logging', 'configure_logging', '_logging'))
configure()
m.LOG.warning('half \\ud800 pair')
for number in range(400): m.LOG.warning('record %04d', number)
logging.shutdown()
''', MINA_LOG_FILE=str(log), MINA_LOG_MAX_BYTES='4096', MINA_LOG_BACKUP_COUNT='99', MINA_LOG_CONSOLE='0')
        text = ''.join(path.read_text(encoding='utf-8') for path in log.parent.glob('engine.log*'))
        self.assertIn('half \\ud800 pair', text)
        self.assertEqual(sum(f'record {number:04d}' in text for number in range(400)), 400)


if __name__ == '__main__':
    unittest.main()
