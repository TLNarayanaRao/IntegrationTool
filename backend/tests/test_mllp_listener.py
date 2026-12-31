"""MLLP Receive and MLLP Reply over real connections: in Run, Debug and the exported engine."""
import asyncio
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import main, mllp_listener
from app.debugger import DebugManager
from app.hl7 import HL7Fault, MLLP_END, MLLP_START, mllp_send, parse
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime
from tests.connector_fixtures import certificates


def message(control_id='M1', family='SMITH', kind='ADT^A01', *extra):
    """extra: MSH-13 onwards."""
    header = ['MSH', '^~\\&', 'ADM', 'HOSP', 'MINA', 'LAB', '20261226101500', '', kind, control_id, 'P', '2.5', *extra]
    return '|'.join(header) + f'\rPID|1||4711||{family}^ANNA\r'


def client_certificate(folder):
    """A self-signed client certificate and its key in one PEM file."""
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'hospital')])
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(1).not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256()))
    path = folder / 'client.pem'
    path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return path


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class Sender:
    """A hospital system: one connection, one message at a time."""

    def __init__(self, port, context=None):
        deadline = time.monotonic() + 15
        while True:
            try:
                self.sock = socket.create_connection(('127.0.0.1', port), timeout=15)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(.05)
        if context:
            self.sock = context.wrap_socket(self.sock, server_hostname='localhost')
        self.buffer = b''

    def write(self, text, codec='utf-8'):
        self.sock.sendall(MLLP_START + text.encode(codec) + MLLP_END)

    def read(self, codec='utf-8'):
        while MLLP_END not in self.buffer:
            chunk = self.sock.recv(65536)
            if not chunk:
                return None
            self.buffer += chunk
        frame, self.buffer = self.buffer.split(MLLP_END, 1)
        return parse(frame[1:].decode(codec), decode=False)['values']

    def send(self, text, codec='utf-8'):
        self.write(text, codec)
        return self.read(codec)

    def close(self):
        self.sock.close()


def project(port, reply=None, **config):
    """MLLP Receive, then a fault for patient FAIL, then an optional MLLP Reply."""
    activities = [{'id': 'receive', 'name': 'Receive', 'type': 'basic',
                   'config': {'operation': 'mllp_receive', 'host': '127.0.0.1', 'port': port, **config}},
                  {'id': 'parse', 'name': 'Parse', 'type': 'basic', 'config': {'operation': 'hl7_parse'}},
                  {'id': 'fail', 'name': 'Fail', 'type': 'throw', 'config': {'message': 'no such patient', 'errorType': 'NO_PATIENT'}},
                  {'id': 'log', 'name': 'Log', 'type': 'log', 'config': {'message': 'mllp-marker'}},
                  {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}}]
    links = [('receive', 'parse'), ('parse', 'fail', "${activities.parse.output.values.PID-5.1} == 'FAIL'"), ('parse', 'log', None)]
    if reply:
        activities.append({'id': 'reply', 'name': 'Reply', 'type': 'basic', 'config': {'operation': 'mllp_reply', **reply}})
        links += [('log', 'reply'), ('reply', 'end')]
    else:
        links.append(('log', 'end'))
    transitions = [{'id': f'{link[0]}-{link[1]}', 'source': link[0], 'target': link[1],
                    **({} if len(link) == 2 else {'type': 'success_condition', 'condition': link[2]} if link[2]
                       else {'type': 'success_no_match'})} for link in links]
    return Project.model_validate({'id': 'mllp', 'name': 'MLLP', 'tasks': [
        {'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': activities, 'transitions': transitions}]})


class MllpStudioTests(unittest.TestCase):
    def studio(self, item, exercise, *, debug=False, workers=1):
        """Run `exercise` in a thread against the Studio listener loop of `item`."""
        async def execute():
            runtime = WorkflowRuntime()
            manager = DebugManager(runtime)
            task = item.tasks[0]
            with (patch.object(main, 'runtime', runtime), patch.object(main, 'debugger', manager),
                  patch.object(main, '_publish_runtime_state') as publish, patch.object(main, '_record_execution', new_callable=AsyncMock),
                  patch.object(main, 'append_project_logs') as logs, patch.object(main, '_persist_debug_logs', new_callable=AsyncMock)):
                session = manager.start(item, task.id, {}, {}, {}, [])['sessionId'] if debug else None
                loops = [asyncio.create_task(main._continuous_event_loop(item, task, task.activities[0], 'local', session))
                         for _ in range(workers)]
                self.runtime, self.publish, self.logs = runtime, publish, logs
                self.stop = lambda loop=asyncio.get_running_loop(): loop.call_soon_threadsafe(lambda: [job.cancel() for job in loops])
                try:
                    return await asyncio.wait_for(asyncio.to_thread(exercise), 30)
                finally:
                    for job in loops:
                        job.cancel()
                    await asyncio.gather(*loops, return_exceptions=True)
                    if debug:
                        await manager.stop(session)
                    self.assertEqual(runtime.acknowledgements, {})
                    # A second cancellation leaves the shielded close to finish in its thread.
                    deadline = time.monotonic() + 10
                    while mllp_listener._servers and time.monotonic() < deadline:
                        await asyncio.sleep(.05)
                    self.assertEqual(mllp_listener._servers, {})
        return asyncio.run(execute())

    def messages(self):
        return [entry.get('message', '') for call in self.logs.call_args_list for entry in call.args[2]]

    def test_acknowledgement_follows_the_job_on_one_connection(self):
        for debug in (False, True):
            with self.subTest(debug=debug):
                port = free_port()

                def exercise():
                    sender = Sender(port)
                    first, second, third = sender.send(message('A')), sender.send(message('B', 'FAIL')), sender.send(message('C'))
                    sender.close()
                    return first, second, third
                started = time.monotonic()
                first, second, third = self.studio(project(port), exercise, debug=debug)
                self.assertLess(time.monotonic() - started, 6)  # a rejected message does not delay the next one
                self.assertEqual([(ack['MSA-1'], ack['MSA-2']) for ack in (first, second, third)], [('AA', 'A'), ('AE', 'B'), ('AA', 'C')])
                self.assertEqual((first['MSH-3'], first['MSH-5'], first['MSH-9.2']), ('MINA', 'ADM', 'A01'))
                self.assertEqual(second['ERR-3'], '207')
                self.assertNotIn('no such patient', str(second))  # internal details stay inside

    def test_send_activity_and_frames_sent_together(self):
        port = free_port()

        def exercise():
            sender = Sender(port)
            sender.sock.sendall(b''.join(MLLP_START + message(name).encode() + MLLP_END + b'\n' for name in 'XYZ'))
            batch = [sender.read()['MSA-2'] for _ in range(3)]
            sender.close()
            return batch, mllp_send({'host': '127.0.0.1', 'port': port, 'message': message('S1')}, None)
        batch, sent = self.studio(project(port), exercise)
        self.assertEqual(batch, ['X', 'Y', 'Z'])
        self.assertEqual((sent['ackCode'], sent['acknowledgedControlId']), ('AA', 'S1'))

    def test_reply_activity_answers_with_own_message_or_code(self):
        response = 'MSH|^~\\&|MINA|LAB|ADM|HOSP|20261226||RSP^K22|R1|P|2.5\rMSA|AA|M1\rQAK|Q1|OK\r'
        for mode in ('By the flow', 'After job succeeds'):
            for reply, expected in (({'message': response}, ('AA', 'OK')), ({'ackCode': 'AR', 'ackText': 'closed'}, ('AR', None))):
                with self.subTest(mode=mode, reply=reply):
                    port = free_port()
                    ack = self.studio(project(port, reply, acknowledgeMode=mode), lambda: Sender(port).send(message()))
                    self.assertEqual((ack['MSA-1'], ack.get('QAK-2')), expected)
        port = free_port()  # the flow never answers: the sender must not wait for ever
        self.assertEqual(self.studio(project(port, acknowledgeMode='By the flow'), lambda: Sender(port).send(message()))['MSA-1'], 'AE')

    def test_rejected_messages_start_no_job(self):
        port = free_port()

        def exercise():
            sender = Sender(port)
            result = [sender.send(message('T1', kind='ORU^R01')), sender.send(message('T2', kind='ADT^A99')),
                      sender.send('PID|1||no header\r'), sender.send(message('T3'))]
            time.sleep(.5)
            return result
        wrong_type, wrong_event, broken, good = self.studio(project(port, messageTypes='ADT^A01, ADT_A08; MDM'), exercise)
        self.assertEqual((wrong_type['MSA-1'], wrong_type['ERR-3']), ('AR', '200'))
        self.assertEqual((wrong_event['MSA-1'], wrong_event['MSA-2'], wrong_event['ERR-3']), ('AR', 'T2', '201'))
        self.assertEqual(broken['MSA-1'], 'AR')
        self.assertEqual(good['MSA-1'], 'AA')
        self.assertEqual(sum('mllp-marker' in text for text in self.messages()), 1)
        self.assertTrue(any('T1 was rejected' in text for text in self.messages()), self.messages())

    def test_enhanced_acknowledgement_conditions(self):
        port = free_port()

        def exercise():
            sender = Sender(port)
            codes = [sender.send(message('E1', 'SMITH', 'ADT^A01', '', '', 'AL', 'NE'))['MSA-1'],
                     sender.send(message('E2', 'FAIL', 'ADT^A01', '', '', 'AL', 'NE'))['MSA-1'],
                     sender.send(message('E3', 'SMITH', 'ADT^A01', '', '', 'NE', 'AL'))['MSA-1']]
            sender.write(message('E4', 'SMITH', 'ADT^A01', '', '', 'NE', 'NE'))  # wants no answer
            return codes, sender.send(message('E5'))['MSA-2']
        self.assertEqual(self.studio(project(port), exercise), (['CA', 'CE', 'AA'], 'E5'))

    def test_character_set_and_values(self):
        port = free_port()
        item = project(port)

        def exercise():
            sender = Sender(port)
            text = message('L1', 'MÜLLER', 'ADT^A01', '', '', '', '', '', '8859/1').replace('|HOSP|', '|KÖLN|')
            return sender.send(text, 'latin-1')
        ack = self.studio(item, exercise)
        self.assertEqual((ack['MSA-1'], ack['MSH-6'], ack['MSH-18']), ('AA', 'KÖLN', '8859/1'))
        self.assertIn('MÜLLER', str([call.kwargs.get('result') for call in self.publish.call_args_list]))

    def test_stop_during_a_job_sends_no_answer(self):
        port = free_port()
        item = project(port)
        item.tasks[0].activities[3].type = 'basic'
        item.tasks[0].activities[3].config = {'operation': 'sleep', 'duration': 20000}

        def exercise():
            sender = Sender(port)
            sender.write(message())
            time.sleep(1)
            self.assertEqual(len(self.runtime.acknowledgements), 1)
            self.stop()
            try:
                return sender.read()
            except ConnectionError:
                return None
        self.assertIsNone(self.studio(item, exercise))

    def test_parallel_senders_and_shared_port(self):
        port = free_port()
        item = project(port, maxConcurrentMessages=4)
        item.tasks[0].activities[3].type = 'basic'
        item.tasks[0].activities[3].config = {'operation': 'sleep', 'duration': 700}
        self.assertEqual(WorkflowRuntime.listener_worker_count('basic', item.tasks[0].activities[0].config), 4)

        def exercise():
            Sender(port).close()
            codes, started = [], time.monotonic()
            threads = [threading.Thread(target=lambda name=str(n): codes.append(Sender(port).send(message(name))['MSA-1'])) for n in range(4)]
            [thread.start() for thread in threads]
            [thread.join() for thread in threads]
            with self.assertRaisesRegex(HL7Fault, 'already used by another'):
                mllp_listener.acquire(mllp_listener.settings({'host': '127.0.0.1', 'port': port}), 'someone else')
            return codes, time.monotonic() - started
        codes, seconds = self.studio(item, exercise, workers=4)
        self.assertEqual(codes, ['AA'] * 4)
        self.assertLess(seconds, 2.2)

    def test_restart_uses_the_port_at_once(self):
        port = free_port()
        for _ in range(3):
            self.assertEqual(self.studio(project(port), lambda: Sender(port).send(message()))['MSA-1'], 'AA')

    def test_tls_and_client_certificate(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            files = certificates(Path(folder))
            client = client_certificate(Path(folder))
            port = free_port()
            item = project(port, tls=True, certificateFile=str(files['cert']), privateKeyFile=str(files['key']),
                           certificateAuthorityFile=str(client))
            trusted = ssl.create_default_context(cafile=str(files['ca']))
            trusted.check_hostname = False
            trusted.load_cert_chain(str(client))
            anonymous = ssl.create_default_context(cafile=str(files['ca']))
            anonymous.check_hostname = False

            def exercise():
                good = Sender(port, trusted).send(message())['MSA-1']
                try:
                    refused = Sender(port, anonymous).send(message())
                except (ssl.SSLError, OSError):
                    refused = None
                return good, refused
            self.assertEqual(self.studio(item, exercise), ('AA', None))

    def test_limits_and_configuration(self):
        port = free_port()

        def exercise():
            first = Sender(port)
            self.assertEqual(first.send(message())['MSA-1'], 'AA')
            try:
                extra = Sender(port).send(message())
            except OSError:
                extra = None
            first.sock.sendall(b'GET / HTTP/1.1\r\n\r\n')
            try:
                return extra, first.read()
            except OSError:
                return extra, None
        self.assertEqual(self.studio(project(port, maxConnections=1), exercise), (None, None))
        port = free_port()

        def refused():
            try:
                return Sender(port).send(message())
            except OSError:
                return None
        self.assertIsNone(self.studio(project(port, allowedClients='10.0.0.0/8'), refused))
        for wrong in ({}, {'port': 70000}, {'port': 2575, 'allowedClients': 'nowhere'}, {'port': 2575, 'tls': True},
                      {'port': 2575, 'acknowledgeMode': 'Maybe'}):
            with self.assertRaises(HL7Fault):
                mllp_listener.settings(wrong)
        with self.assertRaisesRegex(HL7Fault, 'waits for a reply'):
            asyncio.run(mllp_listener.reply(WorkflowRuntime(), {'ackCode': 'AA'}, {}))


class MappingTests(unittest.TestCase):
    def test_component_values_can_be_mapped(self):
        output = parse(message(family='O^BRIEN'))
        context = {'activities': {'Parse': {'output': output}}, 'last': output, 'input': {}, 'vars': {}, 'properties': {}}
        resolve = WorkflowRuntime().resolve
        for path in ('last.values.PID-5.2', 'Parse.values.PID-5.2', 'activities.Parse.output.values.PID-5.2'):
            self.assertEqual(resolve('${' + path + '}', context), 'BRIEN', path)
        self.assertEqual(resolve('${last.values.PID-5}', context), 'O')
        self.assertEqual(resolve('${last.values.PID-5.9}', context), '')
        self.assertEqual(resolve('${last.segments.1.id}', context), 'PID')


class MllpEngineTests(unittest.TestCase):
    def test_exported_engine_acknowledges_like_studio(self):
        port = free_port()
        item = project(port)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            package = Path(folder, 'mllp.pympkg')
            with zipfile.ZipFile(package, 'w') as archive:
                files = engine_python_files(item.model_dump(), {'local': []})
                self.assertIn('application/engine/mllp_listener.py', files)
                for path, data in files.items():
                    archive.writestr(path, data)
            environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH' and not key.startswith('MINA_')}
            log = open(Path(folder, 'engine.log'), 'w+', encoding='utf-8', errors='replace')  # a pipe nobody reads fills up
            process = subprocess.Popen([sys.executable, str(package), '--environment', 'local'], cwd=folder, env=environment,
                                       stdout=log, stderr=subprocess.STDOUT)
            try:
                sender = Sender(port)
                codes = [sender.send(message('1'))['MSA-1'], sender.send(message('2', 'FAIL'))['MSA-1'], sender.send(message('3'))['MSA-1']]
                sender.close()
            finally:
                process.terminate()
                process.wait(timeout=20)
                log.seek(0)
                output = log.read()
                log.close()
        self.assertEqual(codes, ['AA', 'AE', 'AA'], output[-3000:])
        self.assertEqual(output.count('mllp-marker'), 2, output[-3000:])


if __name__ == '__main__':
    unittest.main()
