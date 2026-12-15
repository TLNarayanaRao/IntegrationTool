import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import httpx
from fastapi.testclient import TestClient

from app import main
from app.event_contracts import review_contract
from app.models import Project


SAMPLES = Path(__file__).resolve().parents[2] / 'frontend/public/samples'
ORDER = {'orderId': 'ORD-101', 'sku': 'WIDGET-7', 'quantity': 2}


class OrdersApiKafkaSampleTests(unittest.TestCase):
    def test_contract_files_match_sample(self):
        project = json.loads((SAMPLES / 'orders-api-kafka.json').read_text(encoding='utf-8'))
        api = json.loads((SAMPLES / 'orders-openapi.json').read_text(encoding='utf-8'))
        event = json.loads((SAMPLES / 'orders-asyncapi.json').read_text(encoding='utf-8'))
        self.assertEqual(project['resources'][0]['config']['openApiDocument'], api)
        validator = next(node for node in project['tasks'][0]['activities'] if node['id'] == 'Validate')
        self.assertEqual(json.loads(validator['config']['asyncApiDocument']), event)
        self.assertEqual(review_contract(event)['operations'], [
            {'id': 'publishOrderCreated', 'action': 'send', 'address': 'orders.created.v1',
             'messages': ['OrderCreated']},
        ])

    def check_flow(self, url, topic):
        with httpx.Client(timeout=12, trust_env=False) as client:
            invalid_http = client.post(url, json={key: value for key, value in ORDER.items() if key != 'quantity'})
            self.assertEqual(invalid_http.status_code, 400, invalid_http.text)
            bad_event = client.post(url, json={**ORDER, 'sku': 'lowercase'})
            self.assertEqual(bad_event.status_code, 422, bad_event.text)
            self.assertEqual(bad_event.json(), {'error': 'Order event does not match the OrderCreated contract'})
            for order in (ORDER, {**ORDER, 'orderId': 'ORD-102'}):
                response = client.post(url, json=order)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json(), {'orderId': order['orderId'], 'status': 'accepted', 'topic': topic})

    def check_mode(self, studio, project, mode, environment, url, topic):
        prefix = f'/api/projects/{project.id}'
        if mode in ('run', 'debug'):
            started = studio.post(f'{prefix}/{mode}', json={'task_id': project.active_task_id,
                'environment': environment, 'pause_on_error': False})
            self.assertEqual(started.status_code, 200, started.text)
            try:
                self.check_flow(url, topic)
            finally:
                if mode == 'debug':
                    stopped = studio.post(f"/api/debug/{started.json()['sessionId']}/action",
                                          json={'action': 'stop'})
                else:
                    stopped = studio.post(f'{prefix}/stop')
                self.assertEqual(stopped.status_code, 200, stopped.text)
            return

        archive = studio.get(f'{prefix}/package', params={'archive': mode, 'environment': environment})
        self.assertEqual(archive.status_code, 200, archive.text if archive.status_code != 200 else '')
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'orders.pympkg'
            path.write_bytes(archive.content)
            with ZipFile(path) as exported:
                exported.extractall(folder)
            log_path = Path(folder) / 'archive.log'
            with log_path.open('w', encoding='utf-8') as log, subprocess.Popen(
                [sys.executable, '-m', 'application.main'], cwd=folder, stdout=log, stderr=subprocess.STDOUT,
            ) as worker:
                try:
                    deadline = time.monotonic() + 25
                    port = project.resources[0].config['port']
                    while True:
                        self.assertIsNone(worker.poll(), log_path.read_text(encoding='utf-8'))
                        try:
                            with socket.create_connection(('127.0.0.1', port), timeout=.5):
                                break
                        except OSError:
                            if time.monotonic() >= deadline:
                                self.fail(log_path.read_text(encoding='utf-8'))
                            time.sleep(.05)
                    try:
                        self.check_flow(url, topic)
                    except AssertionError as error:
                        self.fail(f'{error}\n{log_path.read_text(encoding="utf-8")}')
                finally:
                    worker.terminate()
                    worker.wait(timeout=10)

    def exercise(self, bootstrap=None):
        for mode in ('run', 'debug', 'python-engine', 'python-direct'):
            with self.subTest(mode=mode):
                data = json.loads((SAMPLES / 'orders-api-kafka.json').read_text(encoding='utf-8'))
                with socket.socket() as probe:
                    probe.bind(('127.0.0.1', 0))
                    port = probe.getsockname()[1]
                data['id'] = 'orders-sample-test-' + uuid4().hex
                data['resources'][0]['config']['port'] = port
                topic = 'orders.created.v1'
                environment = 'local'
                if bootstrap:
                    from confluent_kafka.admin import AdminClient, NewTopic
                    environment = 'kafka'
                    topic = 'mina-orders-sample-' + uuid4().hex
                    admin = AdminClient({'bootstrap.servers': bootstrap})
                    admin.create_topics([NewTopic(topic, 1, 1)], operation_timeout=10)[topic].result(15)
                else:
                    data['resources'][1]['id'] += '-' + mode
                    publisher = next(node for node in data['tasks'][0]['activities'] if node['id'] == 'Publish')
                    publisher['config']['resourceId'] = data['resources'][1]['id']
                for prop in data['properties'][environment]:
                    if prop['key'] == 'orders.kafka.topic':
                        prop['value'] = topic
                    if bootstrap and prop['key'] == 'orders.kafka.bootstrapServers':
                        prop['value'] = bootstrap
                project = Project.model_validate(data)
                with patch.object(main, 'get_project', return_value=project), patch.object(
                    main, 'append_project_logs',
                ), TestClient(main.app) as studio:
                    self.check_mode(studio, project, mode, environment, f'http://127.0.0.1:{port}/orders', topic)
                if bootstrap:
                    self.check_kafka_records(bootstrap, topic)

    def check_kafka_records(self, bootstrap, topic):
        from confluent_kafka import Consumer, TopicPartition
        consumer = Consumer({'bootstrap.servers': bootstrap, 'group.id': uuid4().hex, 'enable.auto.commit': False})
        try:
            consumer.assign([TopicPartition(topic, 0, 0)])
            for order_id in ('ORD-101', 'ORD-102'):
                record = consumer.poll(10)
                self.assertIsNotNone(record, 'Expected a published OrderCreated record')
                self.assertIsNone(record.error())
                self.assertEqual(record.key(), order_id.encode())
                self.assertEqual(json.loads(record.value()), {'eventType': 'OrderCreated', **ORDER, 'orderId': order_id})
            self.assertIsNone(consumer.poll(.5), 'A rejected request must not publish to Kafka')
        finally:
            consumer.close()

    def test_memory_profile_in_run_debug_and_both_archives(self):
        self.exercise()

    @unittest.skipUnless(os.getenv('MINA_TEST_ORDERS_KAFKA_BOOTSTRAP'), 'Disposable Kafka is not configured')
    def test_kafka_profile_in_run_debug_and_both_archives(self):
        self.exercise(os.environ['MINA_TEST_ORDERS_KAFKA_BOOTSTRAP'])
