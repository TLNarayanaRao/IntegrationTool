"""Build Catch regression: generated handlers must catch the faults the runtime raises.

The handler shape mirrors frontend/src/catchAIHandlers.ts planExceptionHandlers:
a Catch (Catch All false, exception type) routed to a Throw that maps the caught
type, code, message, details and stack trace. The RUNTIME option is a Catch All
whose Throw leaves the exception type empty so the caught type is kept.
"""
import asyncio
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from app.ai_resilience import exception_path
from app.models import Activity, Project, ProcessDefinition, SharedResource, TaskDefinition, Transition
from app.runtime import WorkflowRuntime
from app.snowflake import SnowflakeAdapterError

FIELDS = ('type', 'code', 'message', 'details', 'stackTrace')


def reference_name(value):
    """studioObjectName.activityReferenceName: ASCII letters, digits, _ and -."""
    return re.sub('-+', '-', re.sub('[^A-Za-z0-9_-]+', '-', value.strip())).strip('-') or 'Activity'


def handler(error_type):
    """One Build Catch route, as planExceptionHandlers generates it."""
    general = error_type == 'RUNTIME'
    label = reference_name('All Faults' if general else error_type)
    catch_id, throw_id = f'Catch-{label}', f'Throw-{label}'
    marker = f'{catch_id}:{error_type}'
    return ([Activity(id=catch_id, type='catch', name=catch_id,
                      config={'operation': 'catch', 'catchAll': general, 'errorType': '' if general else error_type,
                              'errorCode': '', 'generatedByCatchAI': marker}),
             Activity(id=throw_id, type='throw', name=throw_id,
                      config={'operation': 'throw', 'errorType': '' if general else error_type, 'generatedByCatchAI': marker,
                              'inputMappings': {field: '${' + catch_id + '.' + field + '}' for field in FIELDS}})],
            [Transition(id=f'{catch_id}-to-{throw_id}', source=catch_id, target=throw_id, type='success')])


def flow(activity, *types, task_id='main', kind='starter'):
    activities = [Activity(id='start', type='start', name='Start'), activity, Activity(id='end', type='end', name='End')]
    transitions = [Transition(id='a', source='start', target=activity.id), Transition(id='b', source=activity.id, target='end')]
    for error_type in types:
        nodes, edges = handler(error_type)
        activities += nodes
        transitions += edges
    return TaskDefinition(id=task_id, name=task_id, kind=kind, activities=activities, transitions=transitions)


def run(task, project=None, resources=None):
    escaped = {}
    result = asyncio.run(WorkflowRuntime().run(task, {}, resources or {}, {}, project=project, branch_output=escaped))
    caught = [entry for entry in result.logs if entry.get('kind') == 'exception']
    return result, escaped.get('fault') or {}, caught


class BuildCatchRuntimeTests(unittest.TestCase):
    def assertHandled(self, task, fault_type, project=None, resources=None):
        result, fault, caught = run(task, project, resources)
        self.assertEqual(result.status, 'failed')
        # Only the matching handler catches the fault. A generated Catch All may then
        # catch the handler's rethrow (route_catch gives each Catch one use per job).
        handlers = [entry['activityId'] for entry in caught]
        self.assertTrue(handlers, 'no handler caught the fault')
        self.assertEqual({entry['fault']['type'] for entry in caught}, {fault_type}, caught)
        self.assertIn(handlers[0], {f'Catch-{reference_name(fault_type)}', 'Catch-All-Faults'})
        self.assertTrue(set(handlers[1:]) <= {'Catch-All-Faults'} and len(handlers) == len(set(handlers)), handlers)
        # The last Throw re-raises the caught fault with its mapped details.
        original = caught[0]['fault']
        self.assertEqual(fault['type'], fault_type)
        self.assertEqual(fault['activityId'], handlers[-1].replace('Catch-', 'Throw-', 1))
        self.assertEqual((fault['message'], fault['code']), (original['message'], original['code']))
        # faults.configured_fault adds the mapped stack trace to the details.
        self.assertEqual({k: v for k, v in fault['details'].items() if k != 'stackTrace'}, original['details'])
        self.assertTrue(fault['details'].get('stackTrace'))
        return fault, original

    def test_file_fault_uses_python_class_name(self):
        missing = os.path.join(tempfile.gettempdir(), 'mina-build-catch-missing', 'absent.txt')
        reader = Activity(id='read', type='file', name='Read', config={'operation': 'read', 'path': missing})
        # The documented FILE_NOT_FOUND never matches: the runtime raises FileNotFoundError.
        result, _, caught = run(flow(reader, 'FILE_NOT_FOUND'))
        self.assertEqual((result.status, caught), ('failed', []))
        self.assertHandled(flow(reader, 'FILE_NOT_FOUND', 'FileNotFoundError'), 'FileNotFoundError')

    def test_parser_fault_is_caught_by_its_own_handler_only(self):
        parser = Activity(id='parse', type='json', name='Parse', config={'operation': 'parse', 'jsonString': '{bad'})
        self.assertHandled(flow(parser, 'FileNotFoundError', 'JSONParserException', 'RUNTIME'), 'JSONParserException')

    def test_business_fault_code_details_and_unicode_type_arrive_in_throw(self):
        error_type = 'Ошибка-Zahlung ü/1'
        thrower = Activity(id='reject', type='throw', name='Reject', config={
            'errorType': error_type, 'code': 'ORDER_7', 'message': 'Rejected', 'details': '{"field": "id"}'})
        fault, caught = self.assertHandled(flow(thrower, error_type), error_type)
        self.assertEqual((fault['code'], fault['message'], fault['details']['field']), ('ORDER_7', 'Rejected', 'id'))
        self.assertEqual(caught['details'], {'field': 'id'})

    def test_broker_faults_use_documented_types_not_socket_class_names(self):
        async def offline(self, *args, **kwargs):
            raise TimeoutError('broker timed out')
        sender = Activity(id='send', type='kafka', name='Send', config={'operation': 'send', 'topic': 'orders'})
        with patch.object(WorkflowRuntime, 'messaging', offline):
            # A TimeoutError Catch (offered before this fix) is never reached.
            result, _, caught = run(flow(sender, 'TimeoutError'))
            self.assertEqual((result.status, caught), ('failed', []))
            fault, _ = self.assertHandled(flow(sender, 'TimeoutError', 'KafkaProducerException'), 'KafkaProducerException')
        self.assertEqual(fault['message'], 'broker timed out')

    def test_snowflake_database_fault_matches_type_not_numbered_name(self):
        resources = {'sf': SharedResource(id='sf', name='sf', type='snowflake', config={})}
        query = Activity(id='query', type='snowflake', name='Query', config={'operation': 'query', 'resourceId': 'sf'})
        failure = SnowflakeAdapterError('Maximum Rows cannot be negative', 'MINA-SNOWFLAKE_DATABASE_JDBC-500014')
        with patch('app.runtime.snowflake_adapter.execute', side_effect=failure):
            result, _, caught = run(flow(query, 'SNOWFLAKE_DATABASE_JDBC-500014'), resources=resources)
            self.assertEqual((result.status, caught), ('failed', []))
            fault, _ = self.assertHandled(flow(query, 'SNOWFLAKE_DATABASE_JDBC'), 'SNOWFLAKE_DATABASE_JDBC', resources=resources)
        self.assertEqual(fault['code'], 'MINA-SNOWFLAKE_DATABASE_JDBC-500014')

    def test_sap_faults_use_documented_sap_types(self):
        resources = {'sap': SharedResource(id='sap', name='sap', type='sap', config={'mode': 'mock'})}
        parser = Activity(id='parse', type='sap', name='Parse', config={
            'operation': 'idoc_parser', 'resourceId': 'sap', 'idocType': 'ORDERS05', 'payload': '<ORDERS05><IDOC>'})
        # The RuntimeError option offered before typed SAP faults never matches the fault type.
        result, _, caught = run(flow(parser, 'RuntimeError'), resources=resources)
        self.assertEqual((result.status, caught), ('failed', []))
        fault, _ = self.assertHandled(flow(parser, 'SAP_IDOC_PARSE', 'RUNTIME'), 'SAP_IDOC_PARSE', resources=resources)
        self.assertEqual(fault['code'], 'MALFORMED_XML')
        from app.java_bridge import JavaBridgeError
        failure = JavaBridgeError('Material not found')
        failure.response = {'ok': False, 'message': 'Material not found', 'errorType': 'com.sap.conn.jco.AbapException',
                            'sapErrorGroup': 'JCO_ERROR_ABAP_EXCEPTION', 'sapErrorKey': 'NOT_FOUND'}
        invoke = Activity(id='invoke', type='sap', name='Invoke', config={
            'operation': 'invoke_rfc_bapi', 'resourceId': 'sap', 'functionName': 'BAPI_MATERIAL_GET_DETAIL', 'payload': {}})
        resources = {'sap': SharedResource(id='sap', name='sap', type='sap', config={
            'mode': 'external', 'applicationServerHost': 'sap.example.test', 'systemNumber': '00', 'client': '100',
            'username': 'RFC_USER', 'password': 'secret'})}
        with patch('app.runtime.sap_adapter._jco_execute', side_effect=failure):
            fault, _ = self.assertHandled(flow(invoke, 'SAP_CONNECTION', 'SAP_ABAP_EXCEPTION'), 'SAP_ABAP_EXCEPTION', resources=resources)
        self.assertEqual(fault['code'], 'NOT_FOUND')

    def test_runtime_option_is_a_catch_all_that_keeps_the_fault_type(self):
        unsupported = Activity(id='odd', type='basic', name='Odd', config={'operation': 'not-an-operation'})
        fault, _ = self.assertHandled(flow(unsupported, 'RUNTIME'), 'RuntimeError')
        self.assertIn('not-an-operation', fault['message'])
        # A specific handler wins over the generated Catch All, whatever the canvas order.
        parser = Activity(id='parse', type='json', name='Parse', config={'operation': 'parse', 'jsonString': '{bad'})
        self.assertHandled(flow(parser, 'RUNTIME', 'JSONParserException'), 'JSONParserException')

    def test_sub_task_fault_passes_through_to_caller_handler(self):
        child = flow(Activity(id='reject', type='throw', name='Reject', config={
            'errorType': 'ChildFault', 'code': 'C-1', 'message': 'child failed'}), task_id='child', kind='subtask')
        call = Activity(id='call', type='call_task', name='Call', config={'taskId': 'child'})
        parent = flow(call, 'ChildFault')
        project = Project(id='catch-regression', name='catch-regression', tasks=[parent, child])
        fault, _ = self.assertHandled(parent, 'ChildFault', project=project)
        self.assertEqual(fault['code'], 'C-1')
        missing = flow(Activity(id='call', type='call_task', name='Call', config={'taskId': 'absent'}), 'TASK_NOT_FOUND')
        self.assertHandled(missing, 'TASK_NOT_FOUND', project=Project(id='p', name='p', tasks=[missing]))


class ResiliencePredictionTests(unittest.TestCase):
    """ai_resilience.exception_path must route faults as runtime.route_catch does."""

    def test_specific_catch_precedes_catch_all_and_unset_catch_all_with_type_is_specific(self):
        nodes = [{'id': 'Source', 'type': 'start', 'config': {}},
                 {'id': 'Default', 'type': 'catch', 'config': {'catchAll': True}},
                 {'id': 'Typed', 'type': 'catch', 'config': {'errorType': 'HttpError'}},
                 {'id': 'Fallback', 'type': 'end', 'config': {}},
                 {'id': 'Reject', 'type': 'rethrow', 'config': {}}]
        edges = [{'source': 'Typed', 'target': 'Fallback', 'type': 'success'},
                 {'source': 'Default', 'target': 'Reject', 'type': 'success'}]
        tasks = {'Router': {'activities': nodes, 'transitions': edges}}
        path, status = exception_path(tasks, ('Router', 'Source'), [], {'type': 'HttpError', 'code': '503'})
        self.assertEqual(([a for _, a in path], status), (['Typed', 'Fallback'], 'completed'))
        path, status = exception_path(tasks, ('Router', 'Source'), [], {'type': 'Other', 'code': ''})
        self.assertEqual(([a for _, a in path], status), (['Default', 'Reject'], 'failed'))

    def test_sub_task_fault_keeps_its_type_in_the_caller(self):
        child = {'activities': [{'id': 'Step', 'type': 'basic', 'config': {}}], 'transitions': []}
        parent = {'activities': [{'id': 'Call', 'type': 'call_task', 'config': {'taskId': 'Child'}},
                                 {'id': 'Typed', 'type': 'catch', 'config': {'catchAll': False, 'errorType': 'ChildFault'}},
                                 {'id': 'Done', 'type': 'end', 'config': {}}],
                  'transitions': [{'source': 'Typed', 'target': 'Done', 'type': 'success'}]}
        tasks = {'Child': child, 'Parent': parent}
        path, status = exception_path(tasks, ('Child', 'Step'), [('Parent', 'Call')], {'type': 'ChildFault', 'code': ''})
        self.assertEqual((path, status), ([('Parent', 'Typed'), ('Parent', 'Done')], 'completed'))
        child['library_origin'] = {'alias': 'shared'}
        path, status = exception_path(tasks, ('Child', 'Step'), [('Parent', 'Call')], {'type': 'ChildFault', 'code': ''})
        self.assertEqual(status, 'failed')

    def test_generated_catch_all_throw_keeps_the_caught_type(self):
        nodes, edges = handler('RUNTIME')
        task = {'activities': [{'id': 'Source', 'type': 'basic', 'config': {}}, *[node.model_dump() for node in nodes],
                               {'id': 'Fallback', 'type': 'end', 'config': {}}],
                'transitions': [edge.model_dump() for edge in edges]}
        parent = {'activities': [{'id': 'Call', 'type': 'call_task', 'config': {}},
                                 {'id': 'Typed', 'type': 'catch', 'config': {'catchAll': False, 'errorType': 'TimeoutError'}},
                                 {'id': 'Done', 'type': 'end', 'config': {}}],
                  'transitions': [{'source': 'Typed', 'target': 'Done', 'type': 'success'}]}
        path, status = exception_path({'Child': task, 'Parent': parent}, ('Child', 'Source'), [('Parent', 'Call')],
                                      {'type': 'TimeoutError', 'code': 'TIMEOUT'})
        self.assertEqual(status, 'completed')
        self.assertEqual(path[-2:], [('Parent', 'Typed'), ('Parent', 'Done')])


if __name__ == '__main__':
    unittest.main()
