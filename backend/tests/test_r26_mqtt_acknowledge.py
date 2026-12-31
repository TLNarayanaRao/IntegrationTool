"""A message is acknowledged after the job: MQTT Receive, in Studio Run, Debug and the exported engine."""
import asyncio
import json
import os
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from app import mqtt_connector as mqtt
from app.debugger import DebugManager
from app.models import Project
from app.mqtt_connector import MqttFault
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime
from tests.test_execution_parity_paths import debug_path
from tests.test_mqtt_connector import _packet, _read_packet, _string


class SessionBroker:
    """MQTT 3.1.1 broker with persistent sessions and QoS 1 redelivery, for one topic tree."""

    def __init__(self, granted=1):
        self.lock, self.granted = threading.RLock(), granted
        self.queues, self.connected, self.acknowledged, self.pings, self.connects = {}, {}, [], 0, 0
        broker = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.client = None
                try:
                    self.serve()
                except OSError:
                    pass
                finally:
                    with broker.lock:
                        if broker.connected.get(self.client) is self:
                            broker.connected.pop(self.client)

            def deliver(self):
                with broker.lock:
                    for entry in broker.queues.get(self.client, []):
                        if entry['sent'] is not self:
                            topic = entry['topic'].encode()
                            flags = 2 | (8 if entry['sent'] else 0)
                            entry['sent'] = self
                            self.request.sendall(_packet(3, flags, struct.pack('!H', len(topic)) + topic
                                                         + struct.pack('!H', entry['id']) + entry['payload']))

            def serve(self):
                while True:
                    kind, _flags, body = _read_packet(self.request)
                    if kind == 1:
                        clean = body[7] & 2
                        self.client, _ = _string(body, 10)
                        with broker.lock:
                            broker.connects += 1
                            if old := broker.connected.get(self.client):  # a second connection closes the first
                                old.request.close()
                            broker.connected[self.client] = self
                            if clean:
                                broker.queues.pop(self.client, None)
                        self.request.sendall(_packet(2, 0, b'\0\0'))
                    elif kind == 8:
                        with broker.lock:
                            broker.queues.setdefault(self.client, [])
                            self.request.sendall(_packet(9, 0, body[:2] + bytes([broker.granted])))
                            self.deliver()
                    elif kind == 4:
                        with broker.lock:
                            number = struct.unpack('!H', body)[0]
                            queue = broker.queues[self.client]
                            broker.acknowledged += [entry['payload'].decode() for entry in queue if entry['id'] == number]
                            queue[:] = [entry for entry in queue if entry['id'] != number]
                    elif kind == 12:
                        broker.pings += 1
                        self.request.sendall(_packet(13, 0, b''))
                    elif kind == 14:
                        return

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = allow_reuse_address = True
        self.server, self.count = Server(('127.0.0.1', 0), Handler), 0
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()

    def publish(self, *payloads, client='orders'):
        with self.lock:
            for payload in payloads:
                self.count += 1
                self.queues.setdefault(client, []).append({'id': self.count, 'topic': 'orders/new', 'payload': payload.encode(), 'sent': None})
            if handler := self.connected.get(client):
                handler.deliver()

    def waiting(self, client='orders'):
        with self.lock:
            return [entry['payload'].decode() for entry in self.queues.get(client, [])]

    def drop(self):
        with self.lock:
            for handler in list(self.connected.values()):
                handler.request.shutdown(2)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def project(port, *steps, groups=(), **config):
    """Start, MQTT Receive, then ``steps``. Input {"fail": true} makes the Fail step end the job."""
    receive = {'operation': 'mqtt_receive', 'host': '127.0.0.1', 'port': port, 'topicFilter': 'orders/#', 'qos': '1', 'clientId': 'orders',
               'cleanSession': False, 'waitSeconds': 1, 'timeoutSeconds': 3, 'acknowledgeMode': 'After job succeeds', **config}
    activities = [{'id': 'start', 'name': 'Start', 'type': 'start', 'config': {}},
                  {'id': 'receive', 'name': 'Receive', 'type': 'basic', 'config': receive}, *steps,
                  {'id': 'route', 'name': 'Route', 'type': 'basic', 'config': {'operation': 'empty'}},
                  {'id': 'fail', 'name': 'Fail', 'type': 'throw', 'config': {'message': 'database is down', 'errorType': 'DB'}},
                  {'id': 'end', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {
                      'count': '${activities.receive.output.count}', 'messages': '${activities.receive.output.messages}'}}}]
    ids = ['start', 'receive', *[step['id'] for step in steps], 'route']
    transitions = [{'id': f't{index}', 'source': a, 'target': b} for index, (a, b) in enumerate(zip(ids, ids[1:]))]
    transitions += [{'id': 'bad', 'source': 'route', 'target': 'fail', 'type': 'success_condition', 'condition': '${input.fail} = true'},
                    {'id': 'good', 'source': 'route', 'target': 'end', 'type': 'success_no_match'}]
    return {'id': 'mqtt', 'name': 'MQTT', 'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': activities,
                                                    'transitions': transitions, 'groups': list(groups)}]}


class MqttAcknowledgementTests(unittest.TestCase):
    def setUp(self):
        self.broker = SessionBroker()
        self.addCleanup(self.broker.stop)
        self.addCleanup(lambda: self.assertEqual(mqtt._held, {}))

    def run_job(self, item, payload=None, runtime=None):
        item = Project.model_validate(item)
        result = asyncio.run((runtime or WorkflowRuntime()).run(item.tasks[0], payload or {}, {}, {}, project=item))
        return result

    def error(self, result):
        return next(entry['message'] for entry in result.logs if entry['level'] == 'ERROR')

    def test_a_failed_job_gets_its_message_again_and_a_successful_job_does_not(self):
        self.broker.publish('first')
        failed = self.run_job(project(self.broker.port), {'fail': True})
        self.assertEqual((failed.status, self.broker.waiting()), ('failed', ['first']))
        result = self.run_job(project(self.broker.port))
        self.assertEqual(result.output['messages'][0]['payload'], 'first')
        self.assertTrue(result.output['messages'][0]['duplicate'])
        self.assertEqual((self.broker.waiting(), self.broker.acknowledged), ([], ['first']))
        self.assertEqual(self.run_job(project(self.broker.port)).output['count'], 0)

    def test_the_default_acknowledges_on_receipt_as_before(self):
        self.broker.publish('first')
        item = project(self.broker.port)
        del item['tasks'][0]['activities'][1]['config']['acknowledgeMode']
        result = self.run_job(item, {'fail': True})
        self.assertEqual(result.status, 'failed')
        time.sleep(.2)
        self.assertEqual(self.broker.waiting(), [])

    def test_only_the_messages_of_the_job_are_acknowledged_and_in_order(self):
        self.broker.publish(*[str(number) for number in range(30)])
        self.assertEqual(self.run_job(project(self.broker.port, maxMessages=20)).output['count'], 20)
        self.assertEqual(self.broker.acknowledged, [str(number) for number in range(20)])
        self.assertEqual(self.broker.waiting(), [str(number) for number in range(20, 30)])

    def test_confirm_message_acknowledges_one_message_and_the_rest_comes_again(self):
        self.broker.publish('a', 'b', 'c')
        confirm = {'id': 'confirm', 'name': 'Confirm', 'type': 'confirm', 'config': {'inputMappings': {'ackId': '${activities.receive.output.messages[2].ackId}'}}}
        result = self.run_job(project(self.broker.port, confirm, maxMessages=3, acknowledgeMode='Client'))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual((self.broker.acknowledged, self.broker.waiting()), (['b'], ['a', 'c']))
        everything = {'id': 'confirm', 'name': 'Confirm', 'type': 'confirm', 'config': {}}
        self.run_job(project(self.broker.port, everything, maxMessages=2, acknowledgeMode='Client'), {'fail': True})
        self.assertEqual(self.broker.waiting(), [])  # confirmed before the job failed

    def test_a_long_job_keeps_the_connection_alive(self):
        self.broker.publish('slow')
        sleep = {'id': 'sleep', 'name': 'Sleep', 'type': 'basic', 'config': {'operation': 'sleep', 'duration': 2.5, 'unit': 'seconds'}}
        self.assertEqual(self.run_job(project(self.broker.port, sleep, keepAliveSeconds=1)).status, 'completed')
        self.assertGreaterEqual(self.broker.pings, 3)
        self.assertEqual((self.broker.waiting(), self.broker.connects), ([], 1))

    def test_a_connection_that_was_lost_during_the_job_is_reported_and_the_message_comes_again(self):
        self.broker.publish('kept')
        sleep = {'id': 'sleep', 'name': 'Sleep', 'type': 'basic', 'config': {'operation': 'sleep', 'duration': 1, 'unit': 'seconds'}}
        timer = threading.Timer(.5, self.broker.drop)
        timer.start()
        result = self.run_job(project(self.broker.port, sleep))
        timer.join()
        self.assertEqual(result.status, 'completed')
        self.assertIn('may be redelivered', self.error(result))
        self.assertEqual(self.broker.waiting(), ['kept'])

    def test_a_loop_that_receives_again_uses_the_same_connection(self):
        self.broker.publish(*'abcde')
        item = project(self.broker.port, groups=[{'id': 'loop', 'type': 'repeat', 'name': 'Loop', 'member_activity_ids': ['receive'], 'config': {'count': 5}}])
        self.assertEqual(self.run_job(item, {'fail': True}).status, 'failed')
        self.assertEqual((self.broker.connects, self.broker.waiting()), (1, list('abcde')))
        self.assertEqual(self.run_job(item).status, 'completed')
        self.assertEqual((self.broker.connects, self.broker.waiting()), (2, []))

    def test_two_jobs_with_one_client_id_do_not_take_each_others_messages(self):
        self.broker.publish('one', 'two', 'three', 'four')
        sleep = {'id': 'sleep', 'name': 'Sleep', 'type': 'basic', 'config': {'operation': 'sleep', 'duration': .2, 'unit': 'seconds'}}
        item = Project.model_validate(project(self.broker.port, sleep, waitSeconds=10))
        async def both():
            runtime = WorkflowRuntime()
            return await asyncio.gather(*[runtime.run(item.tasks[0], {}, {}, {}, project=item) for _ in range(4)])
        results = asyncio.run(both())
        self.assertEqual(sorted(result.output['messages'][0]['payload'] for result in results), ['four', 'one', 'three', 'two'])
        self.assertFalse(any(result.output['messages'][0]['duplicate'] for result in results[:1]))
        self.assertEqual(self.broker.waiting(), [])
        self.assertEqual(len(self.broker.acknowledged), 4)

    def test_a_job_that_waits_longer_than_allowed_for_the_client_id_receives_nothing(self):
        self.broker.publish('one', 'two')
        sleep = {'id': 'sleep', 'name': 'Sleep', 'type': 'basic', 'config': {'operation': 'sleep', 'duration': 1.5, 'unit': 'seconds'}}
        item = Project.model_validate(project(self.broker.port, sleep, waitSeconds=.4))
        async def both():
            runtime = WorkflowRuntime()
            return await asyncio.gather(*[runtime.run(item.tasks[0], {}, {}, {}, project=item) for _ in range(2)])
        self.assertEqual([result.output['count'] for result in asyncio.run(both())], [1, 0])
        self.assertEqual(self.broker.waiting(), ['two'])

    def test_a_cancelled_job_leaves_the_message_with_the_broker(self):
        for moment in (.3, 1.5):  # while it waits for a message, and while it works on one
            with self.subTest(moment=moment):
                sleep = {'id': 'sleep', 'name': 'Sleep', 'type': 'basic', 'config': {'operation': 'sleep', 'duration': 60, 'unit': 'seconds'}}
                item = Project.model_validate(project(self.broker.port, sleep, waitSeconds=2))
                async def cancel():
                    runtime = WorkflowRuntime()
                    job = asyncio.create_task(runtime.run(item.tasks[0], {}, {}, {}, project=item))
                    await asyncio.sleep(moment)
                    if moment < 1:
                        job.cancel()
                    self.broker.publish('x')
                    await asyncio.sleep(1)
                    job.cancel()
                    await asyncio.gather(job, return_exceptions=True)
                    while runtime._pending_receives:
                        await asyncio.sleep(.05)
                    self.assertEqual(runtime.acknowledgements, {})
                asyncio.run(cancel())
                self.assertEqual(self.broker.waiting(), ['x'])
                self.broker.queues.clear()

    def test_settings_that_would_lose_the_message_are_refused_with_the_setting_to_change(self):
        for config, text in (({'qos': '0'}, 'Quality of service to 1'), ({'cleanSession': True}, 'Clean session off'),
                             ({'clientId': ''}, 'Client ID'), ({'acknowledgeMode': 'Later'}, 'After job succeeds')):
            with self.subTest(config=config):
                result = self.run_job(project(self.broker.port, **config))
                self.assertEqual(result.status, 'failed')
                self.assertIn(text, self.error(result))
        self.broker.granted = 0
        self.assertIn('only quality of service 0', self.error(self.run_job(project(self.broker.port))))

    def test_debug_acknowledges_on_receipt_like_the_other_brokers(self):
        async def debug(item):
            runtime = WorkflowRuntime()
            manager = DebugManager(runtime)
            item = Project.model_validate(item)
            self.assertEqual((await debug_path(item, 'main', {'fail': True}, manager))['status'], 'failed')
            self.assertEqual(runtime.acknowledgements, {})
        self.broker.publish('first')
        asyncio.run(debug(project(self.broker.port)))
        time.sleep(.2)
        self.assertEqual(self.broker.waiting(), [])
        self.broker.publish('second')
        asyncio.run(debug(project(self.broker.port, acknowledgeMode='Client')))
        self.assertEqual(self.broker.waiting(), ['second'])  # never confirmed

    def test_the_exported_engine_acknowledges_after_the_job(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for name, body in engine_python_files(project(self.broker.port, maxMessages=2), {'local': []}).items():
                path = Path(folder, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            def engine(payload):
                return subprocess.run([sys.executable, '-W', 'ignore', 'run.py', '--task', 'main', '--input', json.dumps(payload)], cwd=folder,
                                      capture_output=True, text=True, encoding='utf-8', timeout=60,
                                      env={**{key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'MINA_'))}, 'MINA_DATA_DIR': folder})
            self.broker.publish('a', 'b')
            self.assertEqual(engine({'fail': True}).returncode, 1)
            self.assertEqual(self.broker.waiting(), ['a', 'b'])
            done = engine({})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual([item['payload'] for item in json.loads(done.stdout)['messages']], ['a', 'b'])
            self.assertEqual(self.broker.waiting(), [])


if __name__ == '__main__':
    unittest.main()
