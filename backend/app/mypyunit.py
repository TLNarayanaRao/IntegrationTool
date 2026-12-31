"""Isolated test execution. Production runtimes never install these hooks."""
import asyncio
from collections import Counter
from copy import deepcopy
from decimal import Decimal
import json
import re
from lxml.etree import LxmlError

from .faults import MinaFault
from .json_exact import dumps_exact, same_numbers


def valid_pointer(value):
    return isinstance(value, str) and (not value or value.startswith('/')) and not re.search(r'~(?![01])', value)


# Each value assertion uses exactly one check. "exists": false asserts the path is absent.
VALUE_CHECKS = ('equals', 'exists', 'contains', 'matches', 'range', 'type')
VALUE_TYPES = ('string', 'number', 'integer', 'boolean', 'object', 'array', 'null')
PATTERN_LIMIT = 512
MATCH_TEXT_LIMIT = 100_000
# Activities that only work on the message in memory: they run for real in a test. Everything that
# reaches a file, a network, a broker, a store or your own Python or Java code needs a mock.
IN_MEMORY_BASIC = frozenset((
    'empty', 'assign', 'get_process_variable', 'get_context', 'set_context', 'get_shared_variable', 'set_shared_variable',
    'checkpoint', 'sleep', 'split_records', 'compress_payload', 'decompress_payload', 'transcode_payload_text',
    'pack_zip_payload', 'unpack_zip_payload', 'cloudevent_encode', 'cloudevent_decode', 'email_parse', 'jwt_sign', 'jwt_verify',
    'encrypt_payload', 'decrypt_payload', 'sign_payload', 'verify_signature', 'data_mask', 'validate_document',
    'edi_parse', 'edi_split', 'edi_render', 'edi_ack_create', 'edi_ack_read', 'webhook_verify', 'webhook_sign', 'hash_payload',
    'schedule_window', 'render_template', 'json_patch', 'query_records', 'hl7_parse', 'hl7_render', 'hl7_ack',
    'yaml_parse', 'yaml_render', 'copybook_parse', 'copybook_render', 'copybook_layout'))
# In memory, but the result depends on the clock or a random value: a recording keeps the first result.
CHANGES_EVERY_RUN = frozenset((
    'checkpoint', 'sleep', 'cloudevent_encode', 'jwt_sign', 'jwt_verify', 'encrypt_payload', 'sign_payload', 'pack_zip_payload',
    'edi_render', 'edi_ack_create', 'webhook_verify', 'webhook_sign', 'schedule_window', 'render_template', 'hl7_render', 'hl7_ack'))
LOG_LEVELS = ('TRACE', 'DEBUG', 'INFO', 'WARN', 'WARNING', 'ERROR', 'FATAL', 'CRITICAL')


def _canonical(value):
    return dumps_exact(same_numbers(value), sort_keys=True, default=str)


def _is_number(value):
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _type_name(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'integer' if value.is_integer() else 'number'
    if isinstance(value, Decimal):
        return 'integer' if value.is_finite() and value == value.to_integral_value() else 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, dict):
        return 'object'
    if isinstance(value, (list, tuple)):
        return 'array'
    return type(value).__name__


def _pattern_matches(pattern, value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return False
    try:
        return re.search(pattern, str(value)[:MATCH_TEXT_LIMIT]) is not None
    except re.error:
        return False


def assert_value(document, rule):
    value = document
    present = True
    for segment in rule.get('path', '').split('/')[1:]:
        key = segment.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, (tuple, list)) and re.fullmatch(r'0|[1-9][0-9]{0,8}', key) and int(key) < len(value):
            value = value[int(key)]
        else:
            present = False
            break
    if 'exists' in rule:
        return present == rule['exists']
    if not present:
        return False
    if 'contains' in rule:
        needle = rule['contains']
        if isinstance(value, str):
            return isinstance(needle, str) and needle in value
        if isinstance(value, (list, tuple)):
            return any(_canonical(item) == _canonical(needle) for item in value)
        if isinstance(value, dict):
            return isinstance(needle, str) and needle in value
        return False
    if 'matches' in rule:
        return _pattern_matches(rule['matches'], value)
    if 'range' in rule:
        bounds = rule['range']
        if not _is_number(value):
            return False
        return ((bounds.get('min') is None or value >= bounds['min'])
                and (bounds.get('max') is None or value <= bounds['max']))
    if 'type' in rule:
        actual = _type_name(value)
        return actual == rule['type'] or (rule['type'] == 'number' and actual == 'integer')
    return _canonical(value) == _canonical(rule['equals'])


def assert_logs(logs, rule):
    """True when a log entry with the level and message text was (or, with exists false, was not) written."""
    level = str(rule.get('level') or '').upper()
    level = 'WARN' if level == 'WARNING' else level
    found = False
    for entry in logs or ():
        if not isinstance(entry, dict):
            continue
        entry_level = str(entry.get('level') or '').upper()
        entry_level = 'WARN' if entry_level == 'WARNING' else entry_level
        if level and entry_level != level:
            continue
        message = str(entry.get('message') or '')
        if 'contains' in rule and rule['contains'] not in message:
            continue
        if 'matches' in rule and not _pattern_matches(rule['matches'], message):
            continue
        found = True
        break
    return found == rule.get('exists', True)


def valid_value_check(rule):
    checks = [key for key in VALUE_CHECKS if key in rule]
    if len(checks) != 1:
        return False
    check = checks[0]
    if check == 'exists':
        return type(rule['exists']) is bool
    if check == 'matches':
        return valid_pattern(rule['matches'])
    if check == 'range':
        bounds = rule['range']
        if not isinstance(bounds, dict) or set(bounds) - {'min', 'max'} or not bounds:
            return False
        if any(bounds.get(key) is not None and not _is_number(bounds[key]) for key in ('min', 'max')):
            return False
        return bounds.get('min') is None or bounds.get('max') is None or bounds['min'] <= bounds['max']
    if check == 'type':
        return rule['type'] in VALUE_TYPES
    return True


def valid_pattern(pattern):
    if not isinstance(pattern, str) or not pattern or len(pattern) > PATTERN_LIMIT:
        return False
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def valid_log_rule(rule):
    if set(rule) - {'on', 'level', 'contains', 'matches', 'exists'}:
        return False
    if not any(key in rule for key in ('level', 'contains', 'matches')):
        return False
    if 'level' in rule and (not isinstance(rule['level'], str) or rule['level'].upper() not in LOG_LEVELS):
        return False
    if 'contains' in rule and (not isinstance(rule['contains'], str) or not rule['contains']):
        return False
    if 'matches' in rule and not valid_pattern(rule['matches']):
        return False
    return type(rule.get('exists', True)) is bool


def valid_ignore_path(value):
    # "*" in a segment matches every key or array index (e.g. /items/*/updatedAt).
    return isinstance(value, str) and value.startswith('/') and len(value) <= 512 and valid_pointer(value)


def without_paths(value, paths):
    """Return a copy of value with the JSON Pointer paths removed (volatile fields)."""
    if not paths:
        return value
    result = deepcopy(value)
    for path in paths:
        segments = [part.replace('~1', '/').replace('~0', '~') for part in path.split('/')[1:]]
        _remove_path(result, segments)
    return result


def _remove_path(node, segments):
    if not segments:
        return
    head, rest = segments[0], segments[1:]
    if isinstance(node, dict):
        keys = list(node) if head == '*' else [head] if head in node else []
        for key in keys:
            if rest:
                _remove_path(node[key], rest)
            else:
                del node[key]
    elif isinstance(node, list):
        if head == '*':
            indexes = range(len(node))
        elif re.fullmatch(r'0|[1-9][0-9]{0,8}', head) and int(head) < len(node):
            indexes = [int(head)]
        else:
            indexes = []
        if rest:
            for index in indexes:
                _remove_path(node[index], rest)
        else:
            # Removing an array element would shift its siblings; blank it instead.
            for index in indexes:
                node[index] = None


def validate_mock(outcome, index):
    if not isinstance(outcome, dict) or ('output' in outcome) == ('fault' in outcome):
        raise ValueError(f'Case {index}: a mock outcome needs exactly one output or fault')
    if 'fault' in outcome:
        fault = outcome['fault']
        if (not isinstance(fault, dict) or not isinstance(fault.get('message'), str)
                or any(not isinstance(fault.get(key, ''), str) for key in ('type', 'code'))
                or not isinstance(fault.get('details', {}), dict)):
            raise ValueError(f'Case {index}: a mock fault needs a message and optional type, code and object details')


def mock_outcome(mock, attempt):
    """The outcome a mock row gives for a 1-based attempt, or None when its sequence is exhausted."""
    if 'sequence' not in mock:
        return mock
    sequence = mock['sequence']
    if attempt > len(sequence) and not mock.get('repeatLast'):
        return None
    return sequence[min(attempt, len(sequence)) - 1]


def mock_fault(fault, fault_class):
    return fault_class(fault['message'], fault_type=fault.get('type', 'UserDefinedException'),
                       code=fault.get('code', ''), details=deepcopy(fault.get('details')))


def debug_mock_table(project, suite_name, case_number=None):
    """Mocks of one MYPYUnit case (or all cases, first row wins) for Debug with mocks.

    Returns ``{(task_id, activity_id): row}``. Rows are validated like a suite
    case, but the case's input, assertions and expectations are not used.
    """
    suite = (project.test_suites or {}).get(suite_name) if isinstance(suite_name, str) else None
    cases = suite.get('cases') if isinstance(suite, dict) else None
    if not isinstance(cases, list) or not cases:
        raise ValueError(f'MYPYUnit suite {suite_name!r} was not found or has no cases')
    if case_number is not None:
        if type(case_number) is not int or not 1 <= case_number <= len(cases):
            raise ValueError(f'Choose a case from 1 to {len(cases)} in suite {suite_name!r}')
        selected = [(case_number, cases[case_number - 1])]
    else:
        selected = list(enumerate(cases, 1))
    activities = {task.id: {activity.id for activity in task.activities} for task in project.tasks}
    table = {}
    for index, case in selected:
        rows = case.get('mocks', []) if isinstance(case, dict) else None
        if not isinstance(rows, list):
            raise ValueError(f'Case {index}: mocks must be an array')
        for row in rows:
            if not isinstance(row, dict) or not all(isinstance(row.get(key), str) for key in ('task', 'activity')):
                raise ValueError(f'Case {index}: each mock needs task and activity IDs')
            if row['activity'] not in activities.get(row['task'], ()):
                continue  # the activity was removed after the suite was written
            if 'sequence' in row:
                if not isinstance(row['sequence'], list) or not row['sequence']:
                    raise ValueError(f'Case {index}: a mock sequence needs at least one outcome')
                for outcome in row['sequence']:
                    validate_mock(outcome, index)
            else:
                validate_mock(row, index)
            table.setdefault((row['task'], row['activity']), deepcopy(row))
    if not table:
        raise ValueError(f'Suite {suite_name!r} has no mocks for activities in this project')
    return table


def attempt_key(row):
    return row['task'], row['activity'], row.get('attempt', 1)


def valid_attempt(row, activities):
    return (isinstance(row, dict)
            and all(isinstance(row.get(key), str) for key in ('task', 'activity'))
            and row['activity'] in activities.get(row['task'], ())
            and type(row.get('attempt', 1)) is int and row.get('attempt', 1) > 0)


def validate_suite(project, suite):
    cases = suite.get('cases') if isinstance(suite, dict) else None
    if not isinstance(cases, list) or not 1 <= len(cases) <= 100:
        raise ValueError('A suite needs between 1 and 100 cases')
    tasks = {task.id: task for task in project.tasks}
    activities = {task.id: {activity.id for activity in task.activities} for task in project.tasks}
    prepared = []
    for index, case in enumerate(cases, 1):
        if (not isinstance(case, dict) or not isinstance(case.get('task'), str)
                or case['task'] not in tasks
                or case.get('expectedStatus', 'completed') not in ('completed', 'failed', 'input_rejected')
                or ('expected' in case and case.get('expectedStatus', 'completed') != 'completed')):
            raise ValueError(f'Case {index}: invalid task or expected status')
        if tasks[case['task']].library_origin:
            raise ValueError(f'Case {index}: test a project task that calls the protected library')
        if not isinstance(case.get('name', ''), str) or len(case.get('name', '')) > 120:
            raise ValueError(f'Case {index}: name must be text up to 120 characters')
        if 'timeoutSeconds' in case and (type(case['timeoutSeconds']) is not int or not 1 <= case['timeoutSeconds'] <= 300):
            raise ValueError(f'Case {index}: timeoutSeconds must be an integer from 1 to 300')
        ignore = case.get('ignorePaths', [])
        if (not isinstance(ignore, list) or len(ignore) > 100 or not all(valid_ignore_path(path) for path in ignore)
                or (ignore and 'expected' not in case)):
            raise ValueError(f'Case {index}: ignorePaths needs up to 100 JSON Pointers such as /createdAt and an exact expected output')
        if type(case.get('validateInput', False)) is not bool or case.get('inputFormat', 'json') not in ('json', 'xml'):
            raise ValueError(f'Case {index}: invalid input validation options')
        input_format = case.get('inputFormat', 'json')
        if type(case.get('traceInvocations', False)) is not bool:
            raise ValueError(f'Case {index}: traceInvocations must be a boolean')
        if type(case.get('simulateRetryDelays', False)) is not bool:
            raise ValueError(f'Case {index}: simulateRetryDelays must be a boolean')
        expects_rejection = case.get('expectedStatus') == 'input_rejected'
        if input_format == 'json' and not isinstance(case.get('input', {}), dict):
            raise ValueError(f'Case {index}: JSON input must be an object')
        if expects_rejection or input_format == 'xml' or case.get('validateInput'):
            from .subtask_testing import subtask_input, subtask_start

            task = tasks[case['task']]
            try:
                boundary = subtask_input(project, task, subtask_start(task), case.get('input', {}), input_format=input_format)
            except (ValueError, TypeError, LxmlError, MinaFault) as exc:
                raise ValueError(f'Case {index}: could not use the Subtask Start schema') from exc
            if boundary['format'] == 'none':
                raise ValueError(f'Case {index}: input validation requires a Subtask Start schema')
            if expects_rejection:
                # Record the outcome of the actual boundary check. Even an
                # unexpectedly accepted fixture must not execute the flow.
                case = {**case, '_input_rejected': bool(boundary['errors'])}
            elif boundary['errors']:
                raise ValueError(f"Case {index}: input failed Start schema validation ({len(boundary['errors'])} issues)")
            else:
                case = {**case, 'input': boundary.get('input', case.get('input', {}))}
        if not isinstance(case.get('taskProperties', {}), dict):
            raise ValueError(f'Case {index}: taskProperties must be an object of names and values')
        assertions = case.get('assertions', [])
        if not isinstance(assertions, list) or len(assertions) > 1000:
            raise ValueError(f'Case {index}: assertions must be an array of up to 1,000 entries')
        order = case.get('verifyOrder', [])
        if not isinstance(order, list) or len(order) > 1000 or len(order) == 1:
            raise ValueError(f'Case {index}: verifyOrder needs at least two and at most 1,000 activity attempts')
        if expects_rejection and (assertions or case.get('mocks') or order):
            raise ValueError(f'Case {index}: an input rejection case can only verify zero invocations')
        if 'expected' not in case and not (assertions or case.get('verify') or order or expects_rejection
                                          or case.get('expectedStatus') == 'failed'):
            raise ValueError(f'Case {index}: provide expected output, assertions, invocation checks, or an expected failure or rejection')
        if any(not valid_attempt(row, activities) for row in order):
            raise ValueError(f'Case {index}: verifyOrder requires valid task/activity IDs and positive attempts')
        if len({attempt_key(row) for row in order}) != len(order):
            raise ValueError(f'Case {index}: duplicate activity attempt in verifyOrder')
        for rule in assertions:
            if isinstance(rule, dict) and rule.get('on') == 'log':
                if expects_rejection or not valid_log_rule(rule):
                    raise ValueError(f'Case {index}: a log assertion needs a level (TRACE, DEBUG, INFO, WARN or ERROR), '
                                     'message text to contain or a regular expression to match, and an optional exists flag')
                continue
            if (not isinstance(rule, dict) or rule.get('on', 'result') not in ('result', 'input', 'output', 'fault')
                    or not valid_pointer(rule.get('path', '')) or not valid_value_check(rule)):
                raise ValueError(f'Case {index}: each assertion needs a valid JSON Pointer and exactly one check: '
                                 'equals, exists, contains, matches (regular expression), range {min, max} or type')
            if rule.get('on', 'result') != 'result' and not valid_attempt(rule, activities):
                raise ValueError(f'Case {index}: activity assertions require valid task/activity IDs and a positive attempt')
        for field in ('mocks', 'verify'):
            rows = case.get(field, [])
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ValueError(f'Case {index}: {field} must be an array of up to 1,000 entries')
            seen = set()
            for row in rows:
                if not isinstance(row, dict) or not all(isinstance(row.get(key), str) for key in ('task', 'activity')):
                    raise ValueError(f'Case {index}: each {field} entry needs task and activity IDs')
                key = row['task'], row['activity']
                if key in seen or key[1] not in activities.get(key[0], ()):
                    raise ValueError(f'Case {index}: duplicate or unknown activity in {field}: {key[0]}/{key[1]}')
                seen.add(key)
                if field == 'verify':
                    if type(row.get('times')) is not int or row['times'] < 0:
                        raise ValueError(f'Case {index}: verify times must be a nonnegative integer')
                    if expects_rejection and row['times'] != 0:
                        raise ValueError(f'Case {index}: an input rejection case can only verify zero invocations')
                elif 'sequence' in row:
                    if (not isinstance(row['sequence'], list) or not 1 <= len(row['sequence']) <= 1000
                            or 'output' in row or 'fault' in row or type(row.get('repeatLast', False)) is not bool):
                        raise ValueError(f'Case {index}: a mock sequence needs 1 to 1,000 outcomes and an optional repeatLast flag')
                    for outcome in row['sequence']:
                        validate_mock(outcome, index)
                else:
                    validate_mock(row, index)
        prepared.append(case)
    return prepared


class Probes:
    def __init__(self, case, *, mock_only):
        self.mocks = {(row['task'], row['activity']): row for row in case.get('mocks', [])}
        self.counts = Counter()
        self.blocked = set()
        self.failures = set()
        self.assertions = {}
        self.checked = {}
        self.order_targets = {attempt_key(row) for row in case.get('verifyOrder', [])}
        self.observed_order = []
        self.trace = [] if case.get('traceInvocations') else None
        self.failure = None  # the fault of the activity that ran last, None when it succeeded
        self.simulate_retry_delays = case.get('simulateRetryDelays') is True
        for index, rule in enumerate(case.get('assertions', []), 1):
            if rule.get('on', 'result') not in ('result', 'log'):
                key = rule['task'], rule['activity'], rule.get('attempt', 1), rule['on']
                self.assertions.setdefault(key, []).append((index, rule))
        self.mock_only = mock_only

    def observe(self, key, attempt, phase, value):
        for index, rule in self.assertions.get((*key, attempt, phase), ()):
            self.checked[index] = assert_value(value, rule)

    def block_transaction(self, *_args, **_kwargs):
        self.failures.add('A JDBC transaction loop requires live mode')
        raise ValueError('MYPYUnit isolated mode cannot open a JDBC transaction')

    async def invoke(self, key, kind, config, invoke, fault_class, payload=None):
        self.counts[key] += 1
        attempt = self.counts[key]
        step = None
        if self.trace is not None and len(self.trace) < 100:
            step = {'task': key[0], 'activity': key[1], 'attempt': attempt, 'outcome': 'started'}
            self.trace.append(step)
        if (*key, attempt) in self.order_targets:
            self.observed_order.append({'task': key[0], 'activity': key[1], 'attempt': attempt})
        self.observe(key, attempt, 'input', payload)
        mock = self.mocks.get(key)
        try:
            if mock is not None:
                mock = mock_outcome(mock, attempt)
                if mock is None:
                    self.failures.add(f'{key[0]}/{key[1]}: mock sequence exhausted')
                    raise ValueError('MYPYUnit mock sequence exhausted')
                fault = mock.get('fault')
                if fault is not None:
                    error = mock_fault(fault, fault_class)
                    if self.simulate_retry_delays:
                        # Only the exception created for this mock carries the test clock.
                        error._mypyunit_retry_trace = step if step is not None else {}
                    raise error
                result = deepcopy(mock['output'])
            else:
                if self.mock_only and not self.in_memory(kind, config):
                    self.blocked.add(key)
                    raise ValueError('MYPYUnit requires a mock for this activity')
                result = await invoke()
        except Exception as error:
            if step is not None:
                step['outcome'] = 'fault'
            self.failure = {'task': key[0], 'activity': key[1], 'message': str(error),
                            'type': str(getattr(error, 'fault_type', '') or type(error).__name__)}
            self.observe(key, attempt, 'fault', {
                'type': getattr(error, 'fault_type', type(error).__name__), 'code': getattr(error, 'code', ''),
                'message': str(error), 'details': getattr(error, 'details', {}),
            })
            raise
        if step is not None:
            step['outcome'] = 'success'
        self.failure = None
        self.observe(key, attempt, 'output', result)
        return result

    @staticmethod
    def in_memory(kind, config):
        """Whether an activity can run for real in an isolated test."""
        inputs = config.get('inputMappings') or {}
        if config.get('streamEnabled') or 'streamEnabled' in inputs:
            return False
        if kind in {'mapper', 'transform', 'ai_transform'}:
            return not config.get('xmlStylesheet') and set(inputs) <= {'source', 'payload'}
        if kind == 'flat':
            return 'inputSource' not in inputs and not str(config.get('inputSource') or '').lower().startswith('file')
        if kind == 'basic' and config.get('operation') in IN_MEMORY_BASIC:
            return True
        return kind in {'json', 'xml', 'script_transform', 'http_response'} or Probes.isolated_activity(kind, config)

    @staticmethod
    def isolated_activity(kind, config):
        inputs = config.get('inputMappings') or {}
        if kind in {'mapper', 'transform', 'ai_transform'}:
            # Allow visual in-memory mapping. File-backed transforms, external
            # schema resolution and stylesheet execution require an explicit mock.
            return (not any(config.get(key) for key in (
                'streamEnabled', 'xmlStylesheet', 'generatedXmlBinding', 'nativeXmlOutput',
                'targetSchemaId', 'sourceSchemaId',
            )) and all(Probes.inline_json_contract(config.get(key))
                       for key in ('targetSchemaText', 'targetSchema', 'sourceSchemaText', 'sourceSchema'))
                    and set(inputs) <= {'source', 'payload'})
        if kind == 'basic' and config.get('operation') == 'join_records':
            return set(inputs) <= {'records', 'referenceRows', 'recordKey', 'referenceKey', 'joinMode'}
        if kind == 'basic' and config.get('operation') == 'compare_records':
            return set(inputs) <= {'previousRows', 'currentRows', 'recordKey'}
        if kind == 'basic' and config.get('operation') == 'control_totals':
            return set(inputs) <= {'records','expectedCount','expectedTotal','amountPath','tolerance','onMismatch'}
        if kind == 'call_task':
            return not config.get('spawn') and 'spawn' not in inputs
        return kind in {'start', 'end', 'catch', 'throw', 'rethrow', 'log'}

    @staticmethod
    def inline_json_contract(value):
        if isinstance(value, (dict, bool)) or value in (None, ''):
            return True
        if isinstance(value, str):
            try:
                return isinstance(json.loads(value), (dict, bool))
            except ValueError:
                return False
        return False

    def bind_runtime(self, runtime, fault_class):
        execute = runtime.execute
        begin_group = runtime._begin_group

        async def hooked(activity, context):
            key = context['context']['taskId'], activity.id
            return await self.invoke(key, activity.type, activity.config,
                                     lambda: execute(activity, context), fault_class, context.get('last'))

        runtime.execute = hooked
        if self.mock_only:
            async def guarded_group(plan, context):
                if plan['group'].type == 'transaction_jdbc':
                    self.block_transaction()
                return await begin_group(plan, context)

            runtime._begin_group = guarded_group

    def observation(self, status, output=None, logs=None):
        return {'status': status, 'output': output, 'logs': list(logs or ()),
                'failure': self.failure if status == 'failed' else None,
                'coverage': [{'task': task, 'activity': activity, 'times': count,
                              'mocked': (task, activity) in self.mocks}
                             for (task, activity), count in sorted(self.counts.items())],
                'blocked': [{'task': task, 'activity': activity} for task, activity in sorted(self.blocked)],
                'probeFailures': sorted(self.failures),
                'order': self.observed_order,
                'trace': self.trace or [],
                'assertionResults': {str(index): passed for index, passed in self.checked.items()}}


def activity_names(project):
    """What the Studio shows for each (task, activity) pair, for readable test reports."""
    return {(task.id, activity.id): f'{task.name}/{activity.name}' for task in project.tasks for activity in task.activities}


def missing_mocks(project, case, observation):
    """Every activity in the tasks a case reached that still needs a mock, not only the one that stopped it."""
    reached = {case['task'], *(row['task'] for row in observation['coverage'])}
    mocked = {(row['task'], row['activity']) for row in case.get('mocks', [])}
    return [{'task': task.id, 'activity': activity.id} for task in project.tasks if task.id in reached
            for activity in task.activities
            if (task.id, activity.id) not in mocked and not Probes.in_memory(activity.type, activity.config)]


def different_paths(actual, expected, limit=5):
    """JSON Pointers where two values differ. Values are left out, so a CI report does not show payloads."""
    found = []

    def visit(left, right, path):
        if len(found) > limit or _canonical(left) == _canonical(right):
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in {**right, **left}:
                child = f'{path}/' + str(key).replace('~', '~0').replace('/', '~1')
                if key not in left:
                    found.append(f'{child} (missing)')
                elif key not in right:
                    found.append(f'{child} (not expected)')
                else:
                    visit(left[key], right[key], child)
        elif isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
            if len(left) != len(right):
                found.append(f"{path or 'the list'} ({len(left)} items instead of {len(right)})")
            for index, (one, other) in enumerate(zip(left, right)):
                visit(one, other, f'{path}/{index}')
        else:
            found.append(path or 'the whole value')

    visit(actual, expected, '')
    return ', '.join(found[:limit]) + (' and more' if len(found) > limit else '')


def check_case(case, observation, names=None):
    def label(task, activity):
        return (names or {}).get((task, activity)) or f'{task}/{activity}'

    errors = list(observation['probeFailures'])
    errors.extend(f"Mock required for {label(row['task'], row['activity'])}" for row in observation['blocked'])
    expected_status = case.get('expectedStatus', 'completed')
    if observation['status'] != expected_status:
        failure = observation.get('failure')
        errors.append(f"Expected {expected_status}, received {observation['status']}"
                      + (f" at {label(failure['task'], failure['activity'])} ({failure['type']})" if failure else ''))
    elif 'expected' in case:
        ignore = case.get('ignorePaths')
        actual, expected = without_paths(observation['output'], ignore), without_paths(case['expected'], ignore)
        if not assert_value(actual, {'equals': expected}):
            errors.append('Output differs from expected' + (' (ignoring volatile fields)' if ignore else '')
                          + f': {different_paths(actual, expected)}')
    if observation['status'] == 'failed' and not observation['coverage'] and not errors:
        errors.append('Execution failed before an activity could be observed')
    for index, rule in enumerate(case.get('assertions', []), 1):
        phase = rule.get('on', 'result')
        if phase == 'log':
            if not assert_logs(observation.get('logs'), rule):
                expected = ' '.join(filter(None, (str(rule.get('level') or '').upper() or None,
                                                  rule.get('contains') and repr(rule['contains']),
                                                  rule.get('matches') and f"/{rule['matches']}/")))
                errors.append(f"Assertion {index} (log {expected}) "
                              + ('was not logged' if rule.get('exists', True) else 'was logged'))
            continue
        passed = (observation['status'] == 'completed' and assert_value(observation['output'], rule)
                  if phase == 'result' else observation['assertionResults'].get(str(index)))
        if not passed:
            outcome = 'was not observed' if passed is None else 'did not match'
            errors.append(f"Assertion {index} ({phase} {rule.get('path') or '<root>'}) {outcome}")
    counts = {(row['task'], row['activity']): row['times'] for row in observation['coverage']}
    for row in case.get('verify', []):
        actual = counts.get((row['task'], row['activity']), 0)
        if actual != row['times']:
            errors.append(f"{label(row['task'], row['activity'])}: expected {row['times']} invocations, received {actual}")
    expected_order = [attempt_key(row) for row in case.get('verifyOrder', [])]
    if expected_order:
        observed_order = [attempt_key(row) for row in observation.get('order', [])]
        missing = set(expected_order) - set(observed_order)
        if missing:
            for task, activity, attempt in expected_order:
                if (task, activity, attempt) in missing:
                    errors.append(f'Expected ordered invocation of {label(task, activity)} attempt {attempt} was not observed')
        elif observed_order != expected_order:
            index = next(i for i, (expected, actual) in enumerate(zip(expected_order, observed_order)) if expected != actual)
            task, activity, attempt = expected_order[index]
            errors.append(f'Invocation order differed at position {index + 1}. Expected {label(task, activity)} attempt {attempt}')
    return {**observation, 'passed': not errors, 'errors': errors}


def input_rejection_observation(case):
    if case.get('expectedStatus') == 'input_rejected':
        status = 'input_rejected' if case['_input_rejected'] else 'input_accepted'
        return Probes(case, mock_only=True).observation(status)
    return None


async def run_case(project, case, environment, properties, mode, timeout, *, mock_only=True, probes=None):
    rejection = input_rejection_observation(case)
    if rejection is not None:
        return rejection
    from .debugger import DebugManager
    from .runtime import RuntimeErrorWithLogs, WorkflowRuntime

    runtime = WorkflowRuntime()
    if probes is None:
        probes = Probes(case, mock_only=mock_only)
    mock_only = probes.mock_only
    probes.bind_runtime(runtime, MinaFault)
    resources = {item.id: item for item in project.resources}
    task = next(task for task in project.tasks if task.id == case['task'])
    payload = deepcopy(case.get('input', {}))
    try:
        async with asyncio.timeout(min(timeout, case.get('timeoutSeconds', timeout))):
            if mode == 'Debug':
                debugger = DebugManager(runtime, step_into_calls=False)
                session = debugger.start(project, task.id, payload, resources, properties, [], environment,
                                         pause_on_error=False, capture_trace=False, test_mode=True)
                try:
                    view = await debugger.action(session['sessionId'], 'continue')
                    status, output, logs = view['status'], view.get('output'), list(view.get('logs') or ())
                finally:
                    await debugger.stop(session['sessionId'])
            else:
                try:
                    result = await runtime.run(task, payload, resources, properties, project=project, task_properties=case.get('taskProperties'), environment=environment)
                    status, output, logs = result.status, result.output, result.logs
                except RuntimeErrorWithLogs:
                    status, output, logs = 'failed', None, []
            # Not a plain gather: a run that just ended is still listed, and waiting for it again would never yield.
            await runtime.drain_background()
            return probes.observation(status, output, logs)
    finally:
        jobs = tuple(runtime._detached_runs)
        for job in jobs:
            job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        if not mock_only:
            await asyncio.to_thread(runtime.close_publishers)
