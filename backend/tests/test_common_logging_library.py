"""The Common Logging and Exception Handling library, called the way an application calls it."""
import asyncio
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

from app import integration_libraries as libraries
from app.models import LibraryPin, Project
from app.runtime import WorkflowRuntime

FOLDER = Path(__file__).parents[2] / 'docs/Testing/mina-common-logging-exception'
ARCHIVE = FOLDER / 'common-logging-exception-1.2.0.mlib'
ALIAS = 'common-logging'


def call(name, target, **mappings):
    return {'id': name, 'name': name, 'type': 'call_task', 'config': {
        'taskId': libraries.asset_id(ALIAS, target.lower()),
        'inputMappings': {'payload.' + key.replace('__', '.'): value for key, value in mappings.items()} or {'payload': '{}'}}}


@unittest.skipUnless(ARCHIVE.is_file(), 'the library sample is not part of this checkout')
class CommonLoggingLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = libraries.read_archive(ARCHIVE.read_bytes())

    def project(self, steps, properties=None, name='Orders-App'):
        nodes = [{'id': 'Start', 'name': 'Start', 'type': 'start'}, *steps, {'id': 'End', 'name': 'End', 'type': 'end'}]
        project = Project.model_validate({
            'id': 'logging-consumer', 'name': name,
            'libraries': [LibraryPin(alias=ALIAS, sha256=libraries.digest(self.release),
                                     library=self.release.model_dump(mode='json')).model_dump()],
            'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': nodes,
                       'transitions': [{'id': f't{i}', 'source': a['id'], 'target': b['id']}
                                       for i, (a, b) in enumerate(zip(nodes, nodes[1:]))]}]})
        for item in project.properties['local']:
            key = item.key.removeprefix(f'library.{ALIAS}.common-logging.')
            if key in (properties or {}):
                item.value = properties[key]
        return project

    def run_steps(self, steps, payload=None, properties=None):
        project = self.project(steps, properties)
        result = asyncio.run(WorkflowRuntime().run(
            project.tasks[0], payload or {}, {}, {item.key: item.value for item in project.properties['local']},
            project=project, environment='local'))
        self.assertEqual(result.status, 'completed', [entry['message'] for entry in result.logs if entry['level'] == 'ERROR'])
        return result, [entry for entry in result.logs if entry.get('kind') == 'library_log']

    def test_contract_matches_the_businessworks_module(self):
        names = {task.id: task.name for task in self.release.tasks}
        public = {names[key] for key in self.release.exports['tasks']}
        self.assertEqual(public, {'SetTransactionContext', 'GetTransactionContext', 'LogEvent', 'AuditEvent', 'ExceptionEvent'})
        self.assertIn('LogEntry', names.values())
        self.assertEqual(len(self.release.exports['schemas']), 7)
        defaults = self.release.properties['local']
        self.assertEqual(defaults['CommonLogging.TransactionStates.Delivered'], 'DELIVERED')
        self.assertEqual(defaults['CommonLogging.HttpStatusCodes.NotFound404'], 404)

    def test_every_transformation_is_a_datacompose_with_visible_mappings(self):
        steps = [step for task in self.release.tasks for step in task.activities]
        self.assertFalse([step.name for step in steps if step.type in ('script_transform', 'transform', 'python')])
        composed = [step for step in steps if step.type == 'mapper']
        self.assertGreaterEqual(len(composed), 7)
        for step in composed:
            self.assertTrue(step.config['mappings'] and step.config['targetSchema']['properties'], step.name)

    def test_unlisted_types_and_missing_messages_are_still_logged(self):
        _, entries = self.run_steps([
            call('Odd', 'ExceptionEvent', AppExceptions__AppException__exceptionType='"MY_OWN_TYPE"'),
            call('Late', 'ExceptionEvent', exceptionType='"TIMED_OUT_HERE"', fault__type='"TimeoutError"', fault__message='"late"'),
            call('Empty', 'LogEvent', message='"m"', transactionPayload='{}')])
        odd, late, empty = [json.loads(entry['message']) for entry in entries]
        self.assertEqual(odd['exceptionType'], 'MY_OWN_TYPE')
        self.assertEqual((late['exceptionType'], late['message'], late['exceptionCode']), ('TIMED_OUT_HERE', 'late', 'TimeoutError'))
        self.assertNotIn('transactionPayload', empty)
    def test_no_input_loses_an_entry_or_its_transaction(self):
        _, entries = self.run_steps([
            {**call('Keys', 'LogEvent'), 'config': {'taskId': libraries.asset_id(ALIAS, 'logevent'), 'inputMappings': {
                'payload.message': '"m"', 'payload.businessKeys': '${input.keys}'}}},
            call('Large', 'LogEvent', message='"m"', transactionPayload='${input.large}')],
            payload={'keys': {'k' * 200: 'long', '': 'unnamed', 'ok': '1'}, 'large': '\u6f22' * 3_000_000}, properties={'maxValueLength': 0})
        keys, large = [json.loads(entry['message']) for entry in entries]
        self.assertEqual((keys['message'], keys['ok'], [len(key) for key, value in keys.items() if value == 'long']), ('m', '1', [128]))
        self.assertTrue(large['transactionPayload'].endswith('... [1000000 more characters]'))
        _, [entry] = self.run_steps([call('Short', 'LogEvent', message='"abcdefgh"')], properties={'maxValueLength': 4})
        line = json.loads(entry['message'])
        self.assertEqual((line['message'], len(line['correlationId'])), ('abcd... [4 more characters]', 36))

    def test_a_failed_entry_never_reveals_business_keys(self):
        _, entries = self.run_steps([
            call('Log', 'LogEvent', message='"m"', businessKeys__password='"HUNTER2"', KeyValuePair__key='"token"', KeyValuePair__value='"TOK9"'),
            call('Fault', 'ExceptionEvent', AppExceptions__AppException__message='"bad"', AppExceptions__AppException__KeyValuePair__key='"token"',
                 AppExceptions__AppException__KeyValuePair__value='"TOK9"')], properties={'maskedFields': 'password,token', 'maxValueLength': 'ten'})
        self.assertTrue(entries)
        self.assertNotRegex(json.dumps(entries), 'HUNTER2|TOK9')
    def test_a_copy_saved_in_studio_behaves_the_same(self):
        # Studio saves ${activities.Step.output.field} as ${Step.field}.
        text = re.sub(r'\$\{activities\.([\w-]+)\.output', r'${\1', self.release.model_dump_json())
        original, saved = type(self).release, type(self.release).model_validate_json(text)
        steps = [call('Early', 'LogEvent', message='"early"'),
                 call('Set', 'SetTransactionContext', TransactionContext__transactionId='"so-1"', SearchContext__businessKeys__order='"42"'),
                 call('Bad', 'ExceptionEvent', fault__type='"X"', fault__message='"down"')]
        stable = lambda entries: [{key: value for key, value in json.loads(entry['message']).items() if key in (
            'message', 'origin', 'order', 'exceptionType', 'exceptionCode', 'loggerName')} for entry in entries]
        expected = stable(self.run_steps(steps)[1])
        try:
            type(self).release = saved
            self.assertEqual(stable(self.run_steps(steps)[1]), expected)
        finally:
            type(self).release = original
        self.assertEqual((expected[1]['order'], expected[1]['message']), ('42', 'down'))
    def test_every_entry_of_a_job_shares_one_transaction(self):
        result, entries = self.run_steps([
            call('Early', 'LogEvent', message='"before the context"'),
            call('Set', 'SetTransactionContext', TransactionContext__transactionId='"so-1"', TransactionContext__operation='"ProcessOrder"',
                 ESBHeaderContext__sourceSystem='"SAP"', HTTPHeaderContext__HttpMethod='"POST"', SearchContext__businessKeys__orderNumber='"42"'),
            call('Audit', 'AuditEvent', state='"RECEIVED"', message='"in"', responseCode='integer("200")', KeyValuePair__key='"plant"', KeyValuePair__value='"1000"'),
            call('Again', 'SetTransactionContext', TransactionContext__transactionId='"other"', ESBHeaderContext__requestingUserId='"ann"',
                 ESBHeaderContext__sourceSystem='"changed"', SearchContext__businessKeys__customer='"C9"'),
            call('Log', 'LogEvent', message='"done"'), call('Get', 'GetTransactionContext')])
        early, audit, log = [json.loads(entry['message']) for entry in entries]
        self.assertEqual({early['correlationId'], audit['correlationId'], log['correlationId']}, {result.correlation_id})
        self.assertEqual((audit['transactionId'], audit['externalTransactionId'], audit['origin']), ('SO-1', 'SO-1', 'true'))
        self.assertEqual((audit['state'], audit['responseCode'], audit['orderNumber'], audit['plant']), ('RECEIVED', '200', '42', '1000'))
        self.assertEqual((audit['service'], audit['appSpace'], audit['HttpMethod']), ('Orders-App', 'local', 'POST'))
        # The originating service keeps its identity. Later calls add what was missing.
        self.assertEqual((log['transactionId'], log['sourceSystem'], log['requestingUserId']), ('SO-1', 'SAP', 'ann'))
        self.assertEqual((log['orderNumber'], log['customer']), ('42', 'C9'))
        self.assertEqual(entries[1]['fields']['transactionId'], 'SO-1')
        self.assertEqual(entries[1]['fields']['loggerName'], '_audit.Orders-App')
        self.assertEqual(result.activity_outputs['Get']['output']['TransactionContext']['requestStartTime'], early['requestStartTime'])

    def test_a_passed_correlation_id_marks_a_called_service(self):
        _, entries = self.run_steps([
            call('Set', 'SetTransactionContext', TransactionContext__correlationId='"abc"', TransactionContext__transactionId='"t1"'),
            call('Log', 'LogEvent', message='"x"', eventType='"DEBUG"', logLevel='"WARNING"')])
        line = json.loads(entries[0]['message'])
        self.assertEqual((line['correlationId'], line['origin'], line['transactionId']), ('abc', 'false', 'T1'))
        self.assertEqual((entries[0]['level'], line['loggerName']), ('WARN', '_debug.Orders-App'))

    def test_lines_are_valid_json_for_any_text(self):
        text = 'quote " slash \\ tab\t line\r\nnext é ${properties.secret} {{x}}'
        _, entries = self.run_steps([call('Log', 'LogEvent', message='${input.text}', transactionPayload='${input.text}')], {'text': text})
        line = json.loads(entries[0]['message'])
        self.assertEqual((line['message'], line['transactionPayload']), (text, text))
        self.assertNotIn('\n', entries[0]['message'])

    def test_custom_keys_never_replace_standard_fields_and_secrets_are_masked(self):
        _, entries = self.run_steps([call('Log', 'LogEvent', message='"real"', businessKeys='${input}')],
                                    {'message': 'fake', 'client_secret': 'hunter2', 'Authorization': 'Bearer x', 'nested': {'a': 1}, 'empty': ''})
        line = json.loads(entries[0]['message'])
        self.assertEqual((line['message'], line['customFields']), ('real', {'message': 'fake'}))
        self.assertEqual((line['client_secret'], line['Authorization'], line['nested']), ('****', '****', '{"a":1}'))
        self.assertNotIn('hunter2', json.dumps(entries))

    def test_settings_need_no_configuration_and_the_name_can_be_replaced(self):
        project = self.project([call('Audit', 'AuditEvent', state='"RECEIVED"')])
        self.assertEqual(libraries.unbound_settings(project, 'local'), [])
        _, entries = self.run_steps([call('Audit', 'AuditEvent', state='"RECEIVED"')], properties={'applicationName': 'petm-orders'})
        self.assertEqual(json.loads(entries[0]['message'])['service'], 'petm-orders')

    def test_minimum_level_and_length_limit(self):
        steps = [call('Info', 'LogEvent', message='"hidden"'), call('Bad', 'LogEvent', message='${input.long}', logLevel='"ERROR"')]
        result, entries = self.run_steps(steps, {'long': 'x' * 50}, {'minimumLevel': 'WARN', 'maxValueLength': 10})
        self.assertEqual(len(entries), 1)
        self.assertEqual(json.loads(entries[0]['message'])['message'], 'x' * 10 + '... [40 more characters]')
        self.assertEqual(result.activity_outputs['Info']['output']['logStatus'], 'SKIPPED')
        self.assertEqual(result.activity_outputs['Bad']['output']['logStatus'], 'WRITTEN')

    def test_exception_entries_from_app_exceptions_and_from_a_caught_fault(self):
        exceptions = [{'exceptionType': 'BUSINESS', 'message': 'one', 'exceptionCode': 'B1', 'externalMessage': 'sorry'},
                      {'exceptionType': 'TECHNICAL', 'message': 'two', 'KeyValuePair': [{'key': 'host', 'value': 'db1'}],
                       'ErrorReport': {'StackTrace': 'boom\n Data=<Order/>\tat com.tibco.bw.core.runtime.X', 'Msg': 'timeout', 'MsgCode': 'E9'}}]
        _, entries = self.run_steps([
            call('Listed', 'ExceptionEvent', AppExceptions__AppException='${input.list}'),
            call('Caught', 'ExceptionEvent', fault='${input.fault}'), call('Nothing', 'ExceptionEvent')],
            {'list': exceptions, 'fault': {'type': 'JDBC', 'code': '', 'message': 'no route', 'stackTrace': 'trace', 'activityId': 'Query', 'details': {'sql': 'x'}}})
        one, two, caught, nothing = [json.loads(entry['message']) for entry in entries]
        self.assertTrue(all(entry['level'] == 'ERROR' for entry in entries))
        self.assertEqual((one['exceptionType'], one['exceptionCode'], one['externalMessage']), ('BUSINESS', 'B1', 'sorry'))
        self.assertEqual((two['host'], two['errorMessage'], two['errorCode'], two['data']), ('db1', 'timeout', 'E9', '<Order/>'))
        self.assertEqual((caught['exceptionType'], caught['exceptionCode'], caught['processStack']), ('UNHANDLED', 'JDBC', 'Query'))
        self.assertEqual(nothing['exceptionType'], 'INTERNAL')
        self.assertEqual({item['loggerName'] for item in (one, two, caught, nothing)}, {'_exception.Orders-App'})

    def test_a_logging_failure_never_fails_the_caller(self):
        # A text limit breaks serialization itself, so even the internal entry cannot be built.
        result, entries = self.run_steps([call('Log', 'LogEvent', message='"x"')], properties={'maxValueLength': 'ten'})
        self.assertEqual(result.activity_outputs['Log']['output']['logStatus'], 'FAILED')
        self.assertIn('Common logging could not write an entry', entries[-1]['message'])
        # A malformed key/value list is recorded together with the event that could not be logged.
        result, entries = self.run_steps([call('Log', 'LogEvent', message='"x"', KeyValuePair='"oops"')])
        self.assertIn(result.activity_outputs['Log']['output']['logStatus'], ('WRITTEN', 'FAILED'))
        self.assertTrue(entries)

    def test_parallel_jobs_keep_separate_contexts(self):
        project = self.project([call('Set', 'SetTransactionContext', TransactionContext__transactionId='${input.id}'),
                                call('Log', 'LogEvent', message='${input.id}')])
        properties = {item.key: item.value for item in project.properties['local']}

        async def jobs():
            runtime = WorkflowRuntime()
            return await asyncio.gather(*(runtime.run(project.tasks[0], {'id': f'ORDER-{index}'}, {}, properties, project=project) for index in range(40)))
        for index, result in enumerate(asyncio.run(jobs())):
            line = next(json.loads(entry['message']) for entry in result.logs if entry.get('kind') == 'library_log')
            self.assertEqual((line['transactionId'], line['message']), (f'ORDER-{index}', f'ORDER-{index}'))

    def test_exported_application_writes_each_entry_once(self):
        from app.raw_python import engine_python_files
        project = self.project([call('Set', 'SetTransactionContext', TransactionContext__transactionId='"x1"'), call('Audit', 'AuditEvent', state='"RECEIVED"')])
        profiles = {name: [item.model_dump(mode='json') for item in values] for name, values in project.properties.items()}
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / 'application.pympkg'
            with zipfile.ZipFile(package, 'w') as archive:
                for name, content in engine_python_files(project.model_dump(mode='json'), profiles).items():
                    archive.writestr(name, content)
            completed = subprocess.run([sys.executable, str(package), '--environment', 'local', '--task', 'main'], cwd=folder,
                                       capture_output=True, text=True, encoding='utf-8', timeout=120,
                                       env={key: value for key, value in os.environ.items() if key != 'PYTHONPATH'})
        output = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 0, output[-3000:])
        self.assertEqual(len(re.findall(r'"kind": "library_log"', output)), 1, output[-3000:])
        self.assertIn('Orders-App', output)

    def test_studio_projects_open_with_the_published_release(self):
        for name in ('Common-Logging-Exception.mpkg', 'Orders-With-Common-Logging.mpkg'):
            with zipfile.ZipFile(io.BytesIO((FOLDER / name).read_bytes())) as archive:
                document = json.loads(archive.read('project.json'))
            if document.get('libraries'):
                self.assertEqual(document['libraries'][0]['sha256'], libraries.digest(self.release))
            else:
                self.assertEqual(Project.model_validate(document).tasks[0].kind, 'subtask')


if __name__ == '__main__':
    unittest.main()
