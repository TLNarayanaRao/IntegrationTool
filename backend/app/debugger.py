from __future__ import annotations
import asyncio,hashlib,os,re
from reprlib import repr as short_repr
from collections import defaultdict, deque
from contextvars import ContextVar
from copy import deepcopy
from .debug_trace import DebugTrace
from .execution_analytics import PUBLISH_PHASES, publish_phases
from .flow_graph import parallel_plan
from .group_execution import ROUTED_GROUPS
from time import perf_counter
from uuid import uuid4
from .models import CONTINUOUS_EVENT_OPERATIONS, DebugBreakpointRule, Project, find_subtask, is_event_activity
from .mapping_literals import call_properties, mapped_boundary
from .faults import MinaFault
from .mypyunit import Probes, mock_fault, mock_outcome
from .retry_policy import CircuitPlan, RetryPlan, resolve_advanced_settings
from .runtime import ParallelBranchFault, WorkflowRuntime, application_identity, check_nested_calls, correlation_for
from .runtime_lookups import snapshot as lookup_snapshot
from .debug_details import attach, changed_variables, configuration, step_input, transition_text
from .observability import instrument, messaging_carrier
from .sap import idoc_delivery_details
from .time_utils import log_timestamp
from .tracked_fields import evaluate as evaluate_tracked_fields
from .variable_state import (JSON_TYPES, declared_task_variables, initial_task_variables, matches_task_variable_type,
                             shadowed_task_variables, validate_variable_binding)

_activity_log_context = ContextVar('debug_activity_log_context', default=None)

class _DebugLogs(list):
    def __init__(self,values,limit,session_id):
        super().__init__(values);self.limit=limit;self.dropped=0;self.session_id=session_id
    def append(self,value):
        scope = _activity_log_context.get()
        if scope is not None and scope['sessionId'] == self.session_id:
            value = dict(value)
            for key, field in scope.items():
                if value.get(key) is None:
                    value[key] = field
        super().append(value)
        excess=max(0,len(self)-self.limit)
        if excess:del self[:excess];self.dropped+=excess
    def extend(self,values):
        for value in values:self.append(value)
    def __iadd__(self,values):self.extend(values);return self

class DebugManager:
    def __init__(self, runtime: WorkflowRuntime, *, step_into_calls=True):
        self.step_into_calls = step_into_calls
        self.runtime = runtime
        self.sessions: dict[str, dict] = {}
        def limit(name,default):
            try:return max(1,int(os.environ.get(name,default)))
            except (ValueError,TypeError):return default
        self.history_limit=limit('MINA_DEBUG_HISTORY_LIMIT',8)
        self.log_limit=limit('MINA_DEBUG_LOG_LIMIT',10000)
        self.trace_limit = limit('MINA_DEBUG_TRACE_LIMIT', 5000)

    def _prune_history(self,current):
        terminal=[key for key,state in self.sessions.items()
                  if state.get('status') in ('completed','failed','stopped') and not state.get('_retainForBatch')]
        excess=max(0,len(terminal)-self.history_limit)
        for key in terminal:
            if not excess:break
            if key==current:continue
            self.sessions.pop(key,None);excess-=1

    @staticmethod
    def _branch_context(ctx):
        return {**ctx, 'input': deepcopy(ctx['input']), 'last': deepcopy(ctx['last']),
                'vars': deepcopy(ctx['vars']), 'context': dict(ctx['context']),
                '_iterationFocus': dict(ctx.get('_iterationFocus', {}))}

    def _schedule_branches(self, state, frame, task, edges, target=None):
        trace = state['trace']
        targets = [edge.target for edge in edges]
        if target is not None and target != targets[0]:
            self._redirect(state, frame, target, 'loop pass')
        elif len(targets) > 1:
            stack = frame.setdefault('parallelStack', [])
            plan = parallel_plan([(edge.source, edge.target, edge.type) for edge in task.transitions], targets,
                                 [node.id for node in task.activities if node.type in ('end', 'http_response')],
                                 boundary=stack[-1]['join'] if stack else None, fork=edges[0].source)
            by_target = defaultdict(deque)
            for edge in edges:
                by_target[edge.target].append(edge)
            def traced(part, parent):
                if isinstance(part, str):
                    return {'thread': trace.new_thread('branch', task, part, parent), 'edge': by_target[part].popleft()}
                thread = trace.new_thread('branch group', task, None, parent)
                return {'thread': thread, 'join': part['join'],
                        'branches': [traced(child, thread) for child in part['branches']]}
            self._push_parallel(state, frame, {'join': plan['join'],
                                                'branches': [traced(part, frame.get('threadId')) for part in plan['branches']]},
                                edges[0].source)
        else:
            trace.edge(frame, edges[0])
            frame['activityId'] = targets[0]

    def _push_parallel(self, state, frame, plan, source, *, part=False):
        base = self._branch_context(frame['context'])
        thread = frame.get('threadId')
        state['trace'].set_thread(thread, 'waiting')
        # Like Run, each branch starts from the fork's variables; writes are
        # merged back at the join, and a branch fault is routed once at the
        # fork after every sibling branch has settled.
        frame.setdefault('parallelStack', []).append({
            'join': plan['join'], 'pending': plan['branches'][1:], 'base': base, 'threadId': thread,
            'source': source, 'groupDepth': len(frame['context'].get('groupStack') or ()), 'branchVars': [], 'part': part})
        self._start_parallel_part(state, frame, plan['branches'][0], base)

    @staticmethod
    def _part_target(part):
        while 'edge' not in part:
            part = part['branches'][0]
        return part['edge'].target

    def _start_parallel_part(self, state, frame, part, base):
        frame['context'] = self._branch_context(base)
        frame['context'].pop('_fileBatchCursors', None)
        frame['context'].pop('formatCursors', None)
        frame['threadId'] = part['thread']
        block = frame['parallelStack'][-1]
        block['current'] = self._part_target(part)
        trace = state['trace']
        trace.set_thread(part['thread'], 'active')
        if 'edge' in part:
            trace.edge(frame, part['edge'])
            frame['activityId'] = part['edge'].target
        else:
            self._push_parallel(state, frame, part, block['source'], part=True)

    @staticmethod
    def _merge_branch_variables(state, frame, block):
        """Merge branch Task Variable writes in process activity order, as Run does."""
        variables = block['base']['vars']
        fork = dict(variables)
        written = {}
        for _index, target, values in sorted(block['branchVars'], key=lambda item: (item[0], item[1])):
            if not isinstance(values, dict):
                continue
            for name, value in values.items():
                if name in fork and fork[name] == value:
                    continue
                if name in written and variables.get(name) != value:
                    state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'parallel',
                                          'message': f'Parallel branches {written[name]} and {target} both wrote variable '
                                                     f'{name!r}; keeping the value from {target}',
                                          'taskId': frame['taskId'], 'variable': name, 'sessionId': state['id']})
                variables[name] = value
                written[name] = target

    def _advance_parallel(self, state, frame, terminal=False, failed=False):
        stack = frame.get('parallelStack') or []
        if not stack or not (failed or terminal or frame['activityId'] == stack[-1]['join']): return False
        block = stack[-1]
        output = frame['context']['last']
        trace = state['trace']
        trace.set_thread(frame.get('threadId'), 'failed' if failed else 'completed')
        if not failed:
            process = frame['context'].get('_process')
            order = {node.id: index for index, node in enumerate(getattr(process, 'activities', ()))}
            block['branchVars'].append((order.get(block['current'], len(order)), block['current'],
                                        frame['context']['vars']))
        if block['pending']:
            self._start_parallel_part(state, frame, block['pending'].pop(0), block['base'])
            return True
        stack.pop()
        frame['threadId'] = block['threadId']
        trace.set_thread(frame.get('threadId'), 'active')
        frame['context'] = block['base']
        if 'fault' in block:
            if stack:
                # A failed nested fork fails the enclosing branch, which the message names, as in Run.
                stack[-1].setdefault('fault', self._branch_fault(frame, stack[-1], *block['fault']))
                return self._advance_parallel(state, frame, failed=True)
            # Every sibling settled: route the first branch fault at the fork.
            frame['activityId'] = block['source']
            frame['pendingForkFault'] = block['fault']
            return True
        self._merge_branch_variables(state, frame, block)
        frame['context']['last'] = output
        if block['join'] is not None:
            frame['activityId'] = block['join']
            if stack and block['part']:  # a fork inside a branch leaves the name of that branch
                stack[-1]['current'] = block['join']
            trace.event(frame, 'join', activityId=block['join'])
            return True
        # A terminal nested fork may also finish an enclosing branch.
        return self._advance_parallel(state, frame, terminal=True) if stack else False

    @staticmethod
    def _branch_fault(frame, block, error, fault):
        source = next((item.name for item in getattr(frame['context'].get('_process'), 'activities', ())
                       if item.id == block['source']), block['source'])
        detail = f': {fault["message"]}' if fault.get('message') else ''
        return ParallelBranchFault(f'Parallel branch {block["current"]} failed from {source}{detail}', fault, error), fault

    def _settle_branches(self, state):
        if state['frames']:
            frame = state['frames'][-1]
            while frame.get('parallelStack') and frame['activityId'] == frame['parallelStack'][-1]['join']:
                self._advance_parallel(state, frame)

    @staticmethod
    def _redirect(state, frame, target, reason):
        state['trace'].event(frame, 'redirect', activityId=frame['activityId'], targetActivityId=target, reason=reason)
        frame['activityId'] = target

    def start(self, project: Project, task_id: str, initial: dict, resources: dict, properties: dict, breakpoints: list[str], environment: str = 'local', breakpoint_conditions: dict[str, str] | None = None, watches: list[str] | None = None, pause_on_error: bool = True, capture_trace: bool = True, *, breakpoint_rules=None, test_mode=False,
              mocks=None, mock_only=False, mock_label='', pause_error_types=None, task_properties=None):
        task = next((item for item in project.tasks if item.id == task_id), None)
        if not task: raise ValueError('Task not found')
        if task.library_origin: raise ValueError('Debug a project task that calls this library subtask.')
        incoming = {edge.target for edge in task.transitions}
        root_activities = [item for item in task.activities if item.id not in incoming]
        starters = [item for item in root_activities if is_event_activity(item)]
        starters = starters or [item for item in task.activities if item.id not in incoming]
        if not starters: raise ValueError('Task has no starting activity')
        session_id = str(uuid4())
        execution_state = {'activities': {}, 'tasks': {task.id: {'name': task.name, 'input': deepcopy(initial), 'activities': {}}}}
        logs = [{'time': log_timestamp(), 'level': 'INFO', 'kind': 'lifecycle', 'message': f'Debug session started: {project.name} / {task.name}', 'taskId': task.id, 'sessionId': session_id}]
        logs=_DebugLogs(logs,self.log_limit,session_id)
        operation = starters[0].config.get('operation')
        continuous_listener = not test_mode and operation in CONTINUOUS_EVENT_OPERATIONS.get(starters[0].type, ())
        group_plans, variables, invalid = {}, {}, None
        try:
            group_plans = self.runtime.compile_groups(task)
            variables = initial_task_variables(task, project.schemas)
        except Exception as error:
            if continuous_listener:
                raise  # refused before it takes a message that every job would fail on
            # Run and the exported application report this as a failed job. So does Debug.
            invalid = error
        deliveries = set()
        context = {'input': initial, 'vars': variables, 'last': initial, 'resources': resources, 'properties': properties, 'project': project, 'runtime': self.runtime, 'logs': logs, 'activities': execution_state['activities'], 'tasks': execution_state['tasks'], 'context': {'taskId': task.id, 'activityId': starters[0].id, 'correlationId': correlation_for(initial, session_id), 'environment': environment, 'debugSessionId': session_id, 'executionId': session_id, 'runId': session_id, **application_identity(project)}, '_process': task, 'groupStack': [], 'jdbcTransactions': {}, '_deliveryScope': deliveries, '_jobVariables': {}}
        if task.kind == 'subtask':
            context['context']['properties'] = dict(task_properties or {})
        context['_applicationVariables'] = self.runtime.shared_variables.bind_application(project.id, project.shared_variables)
        context['_variableEnvironment'] = environment or 'local'
        if continuous_listener:
            context['vars'].clear()
        else:
            context['_lookupOverrides'] = lookup_snapshot(project, environment)
        self.sessions[session_id] = {
            'id': session_id, 'project': project, 'environment': environment, 'executionState': execution_state,
            'frames': [{'taskId': task.id, 'activityId': starters[0].id, 'context': context}],
            'breakpoints': set(breakpoints), 'logs': logs, 'status': 'listening' if continuous_listener else 'paused',
            'breakpointConditions': dict(breakpoint_conditions or {}), 'watches': list(dict.fromkeys(watches or [])),
            'pauseOnError': bool(pause_on_error), 'pauseReason': 'event-listener' if continuous_listener else 'entry',
            'listenerMode': continuous_listener, 'listenerTaskId': task.id, 'listenerActivityId': starters[0].id,
            'initial': initial, 'resources': resources, 'properties': properties,
            'groupPlans': {task.id: group_plans},
            'trace': DebugTrace(self.trace_limit, capture_trace),
            'entryTaskId': task.id,
            'deliveryScope': deliveries,
            'applicationVariables': context['_applicationVariables'],
            'stopRequested': False,
            'pauseErrorTypes': self._error_types(pause_error_types),
        }
        if invalid is not None:
            self.sessions[session_id]['pendingUnhandled'] = invalid
            logs.append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'validation', 'taskId': task.id, 'sessionId': session_id,
                         'message': f'This job cannot run: {WorkflowRuntime.error_text(invalid)}'})
        if mocks:
            self.sessions[session_id].update(suiteMocks=dict(mocks), suiteMockCounts=defaultdict(int),
                                             mockOnly=bool(mock_only), mockLabel=str(mock_label or 'MYPYUnit mocks'))
            logs.append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'debug', 'sessionId': session_id,
                         'message': f'Debug with mocks: {len(mocks)} mocked {"activity" if len(mocks) == 1 else "activities"} '
                                    f'from {mock_label or "MYPYUnit"}' + ('; unmocked connector activities are blocked' if mock_only else '')})
        if continuous_listener:
            logs.append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'listener', 'message': f'{starters[0].name} is ready and waiting for events', 'activityId': starters[0].id, 'taskId': task.id, 'sessionId': session_id})
        self._configure_breakpoint_rules(self.sessions[session_id], breakpoint_rules or [])
        return self.view(self.sessions[session_id])

    @staticmethod
    def _error_types(values):
        """Normalized fault type / code filters. Empty means every error pauses."""
        if values is None:
            return []
        if not isinstance(values, (list, tuple)):
            raise ValueError('Pause error types must be a list of fault types or codes')
        cleaned = []
        for value in values:
            text = str(value or '').strip()
            if not text:
                continue
            if len(text) > 200:
                raise ValueError('A pause error type is limited to 200 characters')
            if text.casefold() not in (item.casefold() for item in cleaned):
                cleaned.append(text)
        if len(cleaned) > 50:
            raise ValueError('Choose up to 50 pause error types')
        return cleaned

    @staticmethod
    def _error_type_selected(state, fault) -> bool:
        """True when Pause on error applies to this fault's type or code."""
        selected = state.get('pauseErrorTypes') or []
        if not selected:
            return True
        fault = fault if isinstance(fault, dict) else {}
        names = {str(fault.get(key) or '').casefold() for key in ('type', 'code')} - {''}
        return any(item.casefold() in names for item in selected)

    def _suite_mock(self, state, task_id, activity):
        """The MYPYUnit mock outcome for this activity in a Debug-with-mocks session.

        Returns None when the activity runs normally, otherwise a dict with
        ``output``, ``fault`` or ``error`` (exhausted sequence / blocked live
        call) and a ``source`` label for the log.
        """
        table = state.get('suiteMocks')
        if not table:
            return None
        key = (task_id, activity.id)
        row = table.get(key)
        label = state.get('mockLabel') or 'MYPYUnit mocks'
        if row is None:
            if state.get('mockOnly') and not Probes.in_memory(activity.type, activity.config):
                return {'error': ValueError(f'Debug with mocks blocked {activity.name}: add a mock for it to {label} '
                                            'or turn off "Block unmocked connector activities"'), 'source': label}
            return None
        counts = state['suiteMockCounts']
        counts[key] += 1
        outcome = mock_outcome(row, counts[key])
        if outcome is None:
            return {'error': ValueError(f'The mock sequence for {activity.name} in {label} is exhausted'), 'source': label}
        if 'fault' in outcome:
            return {'fault': outcome['fault'], 'source': label}
        return {'output': outcome['output'], 'source': f'Mock output from {label}'}

    def _set_next(self, state, options):
        """Move the paused execution point to another activity of the current task (no execution)."""
        if state.get('status') != 'paused' or not state.get('frames'):
            raise ValueError('Pause the debugger before choosing the next activity')
        if state.get('pendingUnhandled') is not None:
            raise ValueError('The job is stopping on an unhandled error; Continue or Stop instead')
        frame = state['frames'][-1]
        task = self._task_index(state, frame['taskId'])[0]
        target_id = options.get('activity_id')
        if options.get('task_id') not in (None, task.id):
            raise ValueError('Set Next Activity can only move within the paused task')
        target = next((item for item in task.activities if item.id == target_id), None)
        if target is None:
            raise ValueError('Select an activity in the paused task')
        if frame.get('parallelStack') or frame.get('parallelQueue'):
            raise ValueError('Set Next Activity is not available inside parallel branches')
        plans = state['groupPlans'].get(task.id) or {}
        def groups_of(activity_id):
            return {group_id for group_id, plan in plans.items() if activity_id in plan['members']}
        current_groups = {item['id'] for item in frame['context'].get('groupStack', [])}
        if groups_of(target.id) != current_groups:
            raise ValueError('Set Next Activity must stay in the same loop as the paused activity')
        frame.pop('pendingSuccess', None)
        frame.pop('pendingListenerEdges', None)
        previous = frame['activityId']
        if previous != target.id:
            self._redirect(state, frame, target.id, 'set next activity')
        state['pauseReason'] = f'set-next:{target.id}'
        state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug', 'sessionId': state['id'],
                              'taskId': task.id, 'activityId': target.id,
                              'message': f'Next activity set to {target.name}; activities in between are not executed'})
        return self.view(state)

    _PATH_SEGMENT = re.compile(r'([^.\[\]]+)((?:\[-?\d+\])*)')

    @classmethod
    def _set_path(cls, target: dict, child: str, value, path: str):
        """Assign ``value`` at a dotted path with ``[index]`` steps, e.g. ``items[0].sku``.

        Missing object keys are created; list indexes must exist (or equal the
        length, which appends). A malformed path, or one that would replace a
        scalar or traverse a list by name, is rejected instead of silently
        writing a literal ``items[0]`` key or discarding a value.
        """
        steps = []
        for segment in child.split('.'):
            match = cls._PATH_SEGMENT.fullmatch(segment)
            if not match:
                raise ValueError(f'Invalid path {path!r}')
            steps.append(match[1])
            steps.extend(int(index) for index in re.findall(r'\[(-?\d+)\]', match[2]))
        current = target
        for position, step in enumerate(steps):
            last = position == len(steps) - 1
            if isinstance(step, int):
                if not isinstance(current, list):
                    raise ValueError(f'{path}: [{step}] applies only to a list')
                if step == len(current) and last:
                    current.append(value)
                    return
                if not -len(current) <= step < len(current):
                    raise ValueError(f'{path}: index {step} is outside the list of {len(current)} item(s)')
                if last:
                    current[step] = value
                    return
                current = current[step]
                continue
            if not isinstance(current, dict):
                raise ValueError(f'{path}: {step!r} cannot be set on a {type(current).__name__} value')
            if last:
                current[step] = value
                return
            if current.get(step) is None:  # missing or null: create the container
                current[step] = [] if isinstance(steps[position + 1], int) else {}
            current = current[step]

    _PREDICATE = re.compile(r'\s(?:==|!=|<=|>=|<|>|=|and|or)\s', re.I)

    def _evaluate(self, expression: str, ctx: dict):
        expression = str(expression or '').strip()
        if not expression: return None
        # A comparison or boolean watch ("${vars.n} > 1") uses the same
        # condition language as transitions and conditional breakpoints.
        if self._PREDICATE.search(re.sub(r'"[^"]*"|\'[^\']*\'', '""', expression)):
            return bool(self.runtime.condition(expression, ctx))
        if '${' in expression:
            return self.runtime.resolve(expression, ctx)
        if re.fullmatch(r'[\w:-]+\(.*\)', expression, re.S):
            return self.runtime.evaluate_function_expression(expression, ctx)
        path = self._EXPRESSION_PATH.fullmatch(expression)
        if path:
            if path[1] not in self._EXPRESSION_ROOTS and path[1] not in (ctx.get('activities') or {}):
                raise ValueError(f'Unknown expression root {path[1]!r}: use input, last, vars, context, '
                                 'properties, activities, tasks or an executed activity name')
            return self.runtime.resolve('${' + expression + '}', ctx)
        raise ValueError('Not an expression: use ${...}, a comparison, a function call or a path such as vars.name')

    _EXPRESSION_PATH = re.compile(r'([A-Za-z_][\w-]*)(?:\.[^.\s\[\]]+|\[(?:-?\d+|\*)\])*')
    _EXPRESSION_ROOTS = frozenset({'input', 'last', 'vars', 'context', 'properties', 'activities', 'tasks',
                                   'attributes', 'connections'})

    @staticmethod
    def _check_declared_variables(state, context, updated):
        """A debug edit of a declared Task Variable obeys its type and schema, like Assign."""
        task = context.get('_process')
        names = declared_task_variables(task) - shadowed_task_variables(context)
        current = context.get('vars') or {}
        declarations = {item.name: item for item in getattr(task, 'task_variables', ())}
        schemas = None
        for name in sorted(names):
            if name not in updated:
                raise ValueError(f'Task variable "{name}" is declared on the task and cannot be removed')
            if name in current and updated[name] == current[name]:
                continue
            declaration = declarations[name]
            if not matches_task_variable_type(updated[name], declaration.data_type):
                actual = JSON_TYPES.get(type(updated[name]), type(updated[name]).__name__)
                raise ValueError(f'Task variable "{name}" expects {declaration.data_type} but received {actual}')
            if declaration.schema_id:
                if schemas is None:
                    schemas = {item.id: item for item in state['project'].schemas}
                validate_variable_binding(name, updated[name], (declaration.schema_id, declaration.schema_root), schemas)

    @staticmethod
    def _configure_breakpoint_rules(state, rules):
        previous = state.get('breakpointRules', {})
        counters = state.get('breakpointHits', {})
        normalized = [DebugBreakpointRule.model_validate(rule) for rule in rules]
        updated = {(rule.task_id, rule.activity_id, rule.phase): rule.model_dump() for rule in normalized}
        state['breakpointRules'] = updated
        state['breakpointHits'] = {key: count for key, count in counters.items()
                                   if key in updated and updated[key] == previous.get(key)}
        DebugManager._warn_unreachable_breakpoints(state, updated)

    @staticmethod
    def _warn_unreachable_breakpoints(state, rules):
        """Say once why a breakpoint can never pause, instead of silently ignoring it."""
        warned = state.setdefault('_breakpointWarnings', set())
        tasks = {task.id: task for task in state['project'].tasks}
        for task_id, activity_id, phase in rules:
            task = tasks.get(task_id)
            activity = next((item for item in task.activities if item.id == activity_id), None) if task else None
            reason = None
            if activity is None:
                reason = ('it is not in the task this session started with; '
                          'restart the debugger after adding or renaming activities')
            else:
                groups = {group.id: group for group in getattr(task, 'groups', ())}
                for group in groups.values():
                    if group.type not in ROUTED_GROUPS:
                        continue
                    members = set(group.member_activity_ids)
                    children = [group.id]
                    while children:
                        parent = children.pop()
                        for child in groups.values():
                            if child.parent_group_id == parent:
                                members.update(child.member_activity_ids)
                                children.append(child.id)
                    if activity_id in members:
                        reason = (f'it is inside the {group.name or group.type} loop, whose branches run as one '
                                  'step in Debug; put the breakpoint on the activity after the loop')
                        break
            key = (task_id, activity_id, phase, reason)
            if reason and key not in warned:
                warned.add(key)
                name = activity.name if activity is not None else activity_id
                state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug', 'sessionId': state['id'],
                                      'taskId': task_id, 'activityId': activity_id,
                                      'message': f'Breakpoint on {name} will not pause: {reason}'})

    @staticmethod
    def _log_location(state, frame, activity=None):
        location = {'sessionId': state['id'], 'debugJob': state['trace'].job, 'threadId': frame.get('threadId'),
                    'taskId': frame['taskId']}
        if activity is not None:
            location.update(activityId=activity.id, activityName=activity.name)
        return location

    def _breakpoint_hit(self, state: dict, activity, frame=None, phase='before') -> bool:
        if not activity or state.get('_ignoreBreakpoints'):
            return False
        frame = frame or state['frames'][-1]
        key = frame['taskId'], activity.id, phase
        rule = state.get('breakpointRules', {}).get(key)
        if rule is not None:
            context = frame['context']
            tags = self._log_location(state, frame, activity)
            try:
                if rule['condition'].strip() and not self.runtime.condition(rule['condition'], context):
                    return False
            except Exception as exc:
                state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug', **tags,
                                      'message': f'Breakpoint condition on {activity.name} failed: {exc}'})
                if rule['mode'] == 'log':
                    return False
                state['pauseReason'] = f'breakpoint-condition-error:{activity.id}'
                return True
            count = state['breakpointHits'].get(key, 0) + 1
            state['breakpointHits'][key] = count
            if count % rule['every']:
                return False
            if rule['mode'] == 'log':
                level = 'INFO'
                message = f'Logpoint {phase} {activity.name} (match {count})'
                if rule['log_expression'].strip():
                    try:
                        message += ': ' + short_repr(self._evaluate(rule['log_expression'], context))
                    except Exception as exc:
                        level = 'WARN'
                        message += ': ' + str(exc)[:400]
                state['logs'].append({'time': log_timestamp(), 'level': level, 'kind': 'debug', **tags, 'message': message})
                return False
            state['pauseReason'] = f'breakpoint-{phase}:{activity.id}'
            return True
        if phase != 'before':
            return False
        if activity.id not in state.get('breakpoints', set()): return False
        expression = str(state.get('breakpointConditions', {}).get(activity.id) or '').strip()
        if not expression:
            state['pauseReason'] = f'breakpoint:{activity.id}'
            return True
        frame = state.get('frames', [])[-1] if state.get('frames') else None
        try:
            matched = bool(self.runtime.condition(expression, frame['context'])) if frame else False
        except Exception as exc:
            state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug', 'message': f'Conditional breakpoint on {activity.name} could not be evaluated: {exc}', **self._log_location(state, frame, activity)})
            matched = True
        if matched: state['pauseReason'] = f'conditional-breakpoint:{activity.id}'
        return matched

    def rearm_listener(self, state: dict, complete_request=True):
        state.pop('_brokerTraceCarrier', None)
        if state.get('suiteMockCounts') is not None:
            state['suiteMockCounts'].clear()  # each event job replays mock sequences from the first outcome
        if complete_request and state.get('httpPending') is not None:
            from .debug_http import finish_request
            finish_request(state)
        if state.get('oneShotEvent'):
            state['listenerMode'] = False
            state['endpoints'] = []
            return
        if not state.get('listenerMode') or state.get('status') == 'stopped' or state.get('stopRequested'): return
        task = next(item for item in state['project'].tasks if item.id == state['listenerTaskId'])
        activity_id = state['listenerActivityId']
        # Preserve the completed result for inspection only. Idle watches and
        # expression evaluation must not use it as the next delivery's input.
        context = {
            'input': state.get('initial', {}), 'vars': {}, 'last': state.get('initial', {}),
            'resources': state['resources'], 'properties': state['properties'], 'project': state['project'],
            'runtime': self.runtime, 'logs': state['logs'], 'activities': {},
            'tasks': {},
            'context': {'taskId': task.id, 'activityId': activity_id, 'correlationId': correlation_for(state.get('initial'), state['id']), 'environment': state['environment'], 'debugSessionId': state['id'], 'executionId': state['id'], 'runId': state['id'], **application_identity(state['project'])},
            '_process': task, 'groupStack': [], 'jdbcTransactions': {}, '_deliveryScope': state['deliveryScope'], '_jobVariables': {},
            '_applicationVariables': state['applicationVariables'],
            '_variableEnvironment': state['environment'] or 'local',
        }
        state['frames'] = [{'taskId': task.id, 'activityId': activity_id, 'context': context}]
        state['status'] = 'listening'
        state['pauseReason'] = 'event-listener'

    async def trigger_event(self, session_id: str, output: dict):
        state = self.sessions.get(session_id)
        if not state or state.get('stopRequested') or not state.get('listenerMode') or state.get('status') != 'listening':
            ignored = set()
            self.runtime.track_delivery(ignored, output)
            await self.runtime.release_delivery_scope(ignored)
            return self.view(state) if state else None
        frame = state['frames'][-1]
        task = next(item for item in state['project'].tasks if item.id == frame['taskId'])
        activity = next(item for item in task.activities if item.id == frame['activityId'])
        self.runtime.track_delivery(state['deliveryScope'], output, managed=self.runtime.as_bool(activity.config.get('confirmOnSuccess')))
        state.pop('lastJobStatus', None)  # Reported for the event job that runs now.
        try:
            return await self._dispatch_event(state, frame, task, activity, output)
        except Exception as exc:
            # Errors during intake (including transition evaluation) happen
            # before the normal execution driver can clean up the delivery.
            if state.get('status') == 'listening':
                await self._settle_event(state, False)
                transport = frame['context'].get('transport')
                if transport is not None:
                    transport['eventFailed'] = True
                state['trace'].finish_job('failed')
                from .debug_http import finish_request
                finish_request(state, str(exc))
                if state.get('oneShotEvent'):
                    state['status'] = 'failed'
                self.rearm_listener(state, complete_request=False)
            raise

    async def _settle_event(self, state, succeeded):
        scope = state['deliveryScope']
        self.runtime.mark_deliveries_ended(scope)
        if succeeded:
            try:
                await self.runtime._run_to_end(self.runtime.confirm_auto_deliveries(scope))
            except Exception as error:
                state['logs'].append({'time': log_timestamp(), 'level': 'ERROR', 'kind': 'connector',
                                      'message': f'Message confirmation failed; the message may be redelivered: {error}',
                                      'taskId': state.get('listenerTaskId')})
        await self.runtime.release_delivery_scope(scope)

    async def _dispatch_event(self, state, frame, task, activity, output):
        intake_started = perf_counter()
        ctx = frame['context']
        # A listener may be idle for hours between jobs. Discard any cached
        # watch evaluation before binding this delivery and all nested calls.
        ctx.pop('_lookupTables', None)
        ctx['_lookupOverrides'] = lookup_snapshot(state['project'], state['environment'])
        execution_state = {'activities': {}, 'tasks': {}}
        state['executionState'] = execution_state
        ctx.update(activities=execution_state['activities'], tasks=execution_state['tasks'])
        self.runtime.begin_task_outputs(task, output, ctx['activities'], ctx['tasks'])
        for key in ('output', 'lastException', 'lastEvaluation', 'lastActivityTest'):
            state.pop(key, None)
        ctx.update(vars=initial_task_variables(task, state['project'].schemas), input=output, last=output)
        ctx['_jobVariables'] = {}
        ctx['context']['activityId'] = activity.id
        ctx['context']['correlationId'] = correlation_for(output, str(uuid4()))
        state['_brokerTraceCarrier'] = messaging_carrier(output)
        trace = state['trace']
        trace.open_job(frame, task)
        trace.resume()
        trace.set_thread(frame.get('threadId'), 'active')
        now = log_timestamp()
        location = self._log_location(state, frame, activity)
        arrival = {'time': now, 'level': 'INFO', 'kind': 'event', 'message': f'Event received: {task.name} / {activity.name}', **location}
        self.runtime.record_activity_output(activity, output, ctx, output)
        operation = activity.config.get('operation') or activity.type
        idoc = activity.type == 'sap' and operation == 'idoc_listener'
        duration = (perf_counter() - intake_started) * 1000
        timing_scope = 'event_handoff'
        if idoc:
            duration += ctx.get('transport', {}).get('sapIntakeMs', 0.0)
            arrival['sapIDoc'] = idoc_delivery_details(output)
            timing_scope = 'idoc_intake'
        arrival.update(activityName=activity.name, activityType=activity.type, operation=operation,
                       durationMs=round(duration, 3), timingScope=timing_scope)
        trace.activity(frame, activity, 'received', duration)
        state['logs'].append(arrival)
        attach(state, event=output, configuration=configuration(activity, state['project']))
        outgoing = [edge for edge in task.transitions if edge.source == activity.id]
        try:
            chosen_edges = self.runtime.select_group_transitions(self.runtime.eligible_success_transitions(outgoing, ctx), ctx, state.get('groupPlans', {}).get(task.id, {}))
        except Exception as error:
            # Like Run, a failing transition condition after the event goes to
            # the group handlers, then the task Catch. Unhandled, it is raised
            # (and fails the intake) as before.
            state.setdefault('groupPlans', {}).setdefault(task.id, self.runtime.compile_groups(task))
            ctx.setdefault('_process', task); ctx.setdefault('groupStack', [])
            previous = state.get('_autoContinue')
            state['_autoContinue'] = True
            try:
                await self._propagate_fault(state, frame, task, activity, error, 0, boundary=True)
            finally:
                if previous is None:
                    state.pop('_autoContinue', None)
                else:
                    state['_autoContinue'] = previous
            if state.get('status') == 'paused':
                trace.suspend()
                return self.view(state)
            return await self._drive(state, 'continue', {}, check_entry=True)
        if not chosen_edges:
            await self._settle_event(state, False)
            if activity.type == 'sap' and ctx.get('transport') is not None:
                ctx['transport']['eventFailed'] = True
            self._log_transition(state, frame, task, activity, outgoing, [])
            message = f'{activity.name} has no matching outgoing transition'
            state['logs'].append({'time': now, 'level': 'ERROR', 'kind': 'event', 'message': message, **location})
            trace.finish_job('failed')
            from .debug_http import finish_request
            finish_request(state, message)
            if state.get('oneShotEvent'):
                state['status'] = 'failed'
            self.rearm_listener(state, complete_request=False)
            return self.view(state)
        next_event = state.pop('breakOnNextEvent', False)
        if self._breakpoint_hit(state, activity, frame, 'after'):
            frame['pendingSuccess'] = True
            frame['pendingListenerEdges'] = chosen_edges
            state['status'] = 'paused'
            trace.suspend()
            return self.view(state)
        self._schedule_branches(state, frame, task, chosen_edges)
        self._settle_branches(state)
        if next_event:
            state['status'] = 'paused'
            state['pauseReason'] = 'next-event'
            trace.suspend()
            return self.view(state)
        return await self._drive(state, 'continue', {}, check_entry=True)

    async def action(self, session_id: str, action: str, options: dict | None = None):
        state = self.sessions.get(session_id)
        if not state: raise ValueError('Debug session not found')
        # Invalidate any conditional poll even when the action keeps us on
        # the same activity (editing a variable, evaluating or configuring).
        state['_revision'] = state.get('_revision', 0) + 1
        if action == 'stop':
            return await self.stop(session_id)
        options = options or {}
        if action == 'set_next':
            if state.get('_testing') or state.get('_driver'):
                raise ValueError('Wait for the current debugger command to finish')
            return self._set_next(state, options)
        if action in ('preview_activity', 'test_activity', 'mock_step', 'skip_activity'):
            if state['status'] != 'paused' or state.get('_testing'):
                raise ValueError('Pause the debugger before testing or supplying an activity result')
            frame = state['frames'][-1]
            task_id = options.get('task_id') or frame['taskId']
            task = next((item for item in state['project'].tasks if item.id == task_id), None)
            if not task: raise ValueError('The selected process was not found')
            if task.library_origin: raise ValueError('Select an editable project task in the debugger')
            activity_id = options.get('activity_id') or frame['activityId']
            activity = next((item for item in task.activities if item.id == activity_id), None)
            if not activity: raise ValueError('Select an activity in the selected process')
            if action in ('mock_step', 'skip_activity'):
                skip = action == 'skip_activity'
                if frame.get('pendingSuccess'):
                    raise ValueError(('Skip' if skip else 'Mock output') + ' is only available before an activity executes')
                if state.get('pendingUnhandled') is not None:
                    raise ValueError('The job is stopping on an unhandled error; Continue or Stop instead')
                if task.id != frame['taskId'] or activity_id != frame['activityId']:
                    raise ValueError(('Only the currently paused activity can be skipped' if skip
                                      else 'Mock output can only be supplied for the currently paused activity'))
                if not skip and 'value' not in options: raise ValueError('Supply a mock output value')
                # Skip passes the current payload through unchanged and follows the success transitions.
                state['_mockOutput'] = deepcopy(frame['context'].get('last') if skip else options['value'])
                state['_mockActivityId'] = activity_id
                if skip:
                    state['_mockSource'] = 'Activity skipped (not executed; payload passed through)'
                try:
                    return await self.action(session_id, 'step_over')
                finally:
                    state.pop('_mockOutput', None)
                    state.pop('_mockActivityId', None)
                    state.pop('_mockSource', None)
            source = frame['context']
            ctx = {**source, **{key: deepcopy(source.get(key, {})) for key in
                               ('input', 'last', 'vars', 'context', 'activities', 'tasks', 'properties', '_jobVariables')},
                   'logs': [], 'groupStack': [], 'jdbcTransactions': {}, '_deliveryScope': set(), '_fileBatchCursors': {}}
            ctx['_applicationVariables'] = self.runtime.shared_variables.copy_application(
                source['_applicationVariables'], source['_variableEnvironment'])
            if 'value' in options:
                ctx['input'] = deepcopy(options['value'])
                ctx['last'] = deepcopy(options['value'])
            ctx['context']['activityId'] = activity.id
            ctx['context']['taskId'] = task.id
            ctx['_process'] = task
            if task.id != frame['taskId']:
                ctx['vars'] = initial_task_variables(task, state['project'].schemas)
                ctx['_iterationFocus'] = {}
                ctx['_shadowedTaskVariables'] = set()
                ctx['activities'] = deepcopy(source.get('tasks', {}).get(task.id, {}).get('activities', {}))
            else:
                ctx['_shadowedTaskVariables'] = shadowed_task_variables(source)
            ctx['_debugInputOverrides'] = {activity.id: deepcopy(options.get('fields') or {})}
            result = {'activityId': activity.id, 'activityName': activity.name, 'taskId': task.id,
                      'mode': action, 'input': ctx['input'], 'status': 'preview'}
            started = perf_counter()
            state['_testing'] = True
            state['_testDriver'] = asyncio.current_task()
            try:
                result['resolvedInputs'] = self.runtime.resolve_activity_config(activity, ctx)
                if action == 'test_activity':
                    # Validate the timeout before creating the coroutine so a bad
                    # value cannot leave an un-awaited execution behind.
                    timeout = float(options.get('timeout_seconds', 10))
                    result['output'] = await asyncio.wait_for(self.runtime.execute_with_policy(activity, ctx),
                        timeout=timeout)
                    result['status'] = 'passed'
                    if options.get('assertion'):
                        ctx['last'] = result['output']
                        passed = bool(self.runtime.condition(options['assertion'], ctx))
                        result['assertion'] = {'expression': options['assertion'], 'passed': passed}
                        result['status'] = 'passed' if passed else 'assertion_failed'
            except Exception as exc:
                result.update(status='failed', error=str(exc) or type(exc).__name__)
            finally:
                await self.runtime.release_delivery_scope(ctx['_deliveryScope'])
                state['_testing'] = False
                state.pop('_testDriver', None)
            result['durationMs'] = round((perf_counter() - started) * 1000, 3)
            result['logs'] = ctx['logs']
            state['lastActivityTest'] = result
            state['testHistory'] = (state.get('testHistory', []) + [
                {key: result.get(key) for key in ('activityId', 'activityName', 'mode', 'status', 'durationMs', 'error')}
            ])[-30:]
            return self.view(state)
        if state.get('_testing') and action not in ('configure', 'evaluate'):
            raise ValueError('An activity test is already running')
        if action == 'configure':
            if options.get('breakpoints') is not None: state['breakpoints'] = set(options['breakpoints'])
            if options.get('breakpoint_conditions') is not None: state['breakpointConditions'] = dict(options['breakpoint_conditions'])
            if options.get('breakpoint_rules') is not None: self._configure_breakpoint_rules(state, options['breakpoint_rules'])
            if options.get('watches') is not None: state['watches'] = list(dict.fromkeys(item for item in options['watches'] if str(item).strip()))
            if options.get('pause_on_error') is not None: state['pauseOnError'] = bool(options['pause_on_error'])
            if options.get('pause_on_unhandled') is not None: state['pauseOnUnhandled'] = bool(options['pause_on_unhandled'])
            if options.get('pause_error_types') is not None: state['pauseErrorTypes'] = self._error_types(options['pause_error_types'])
            return self.view(state)
        if action == 'evaluate':
            frame = state.get('frames', [])[-1] if state.get('frames') else None
            expression = str(options.get('expression') or '')
            if not frame:
                # The session ended (finished, stopped, or replaced by a newer Debug of
                # the same project): say so instead of answering "None".
                state['lastEvaluation'] = {'expression': expression,
                                           'error': f"This debug session is {state.get('status') or 'closed'}; there are no values to evaluate. Start Debug again."}
                return self.view(state)
            try: state['lastEvaluation'] = {'expression': expression, 'value': self._evaluate(expression, frame['context'])}
            except Exception as exc: state['lastEvaluation'] = {'expression': expression, 'error': str(exc)}
            return self.view(state)
        if action == 'load_task_input':
            frame = state['frames'][-1] if state.get('frames') else None
            current = self.current_activity(state)
            if (state.get('status') != 'paused' or not frame or not current or current.type != 'start'
                    or options.get('task_id') != frame['taskId'] or options.get('activity_id') != current.id
                    or current.id in frame['context'].get('activities', {}) or 'value' not in options):
                raise ValueError('Pause on the selected task’s Start activity before loading task input')
            context = frame['context']
            context['input'] = deepcopy(options['value'])
            context['last'] = deepcopy(options['value'])
            record = context.get('tasks', {}).get(frame['taskId'])
            if record is not None:
                record['input'] = deepcopy(options['value'])
            return self.view(state)
        if action == 'set_value':
            if state.get('status') != 'paused': raise ValueError('Runtime values can only be changed while the debugger is paused')
            frame = state.get('frames', [])[-1] if state.get('frames') else None
            path = str(options.get('path') or '').strip()
            root, _, child = path.partition('.')
            if not frame or root not in ('input', 'last', 'vars'): raise ValueError('Editable paths are input, last, vars, or their dotted child paths')
            value = deepcopy(options.get('value'))
            if not child and path != root:
                raise ValueError(f'Invalid path {path!r}')
            if not child:
                if root == 'vars' and not isinstance(value, dict): raise ValueError('vars must be a JSON object')
                updated = value
            else:
                updated = deepcopy(frame['context'].get(root, {}))
                if not isinstance(updated, dict): raise ValueError(f'{root} is not an object; replace the entire {root} value instead')
                self._set_path(updated, child, value, path)
            if root == 'vars':
                self._check_declared_variables(state, frame['context'], updated)
            frame['context'][root] = updated
            state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'debug', 'message': f'Debug value changed: {path}', 'sessionId': session_id})
            return self.view(state)
        if state.get('stopRequested') or state['status'] in ('completed', 'failed', 'stopped'):
            return self.view(state)
        if action == 'pause':
            if state['status'] == 'running':
                state['pauseRequested'] = True
            return self.view(state)
        if action == 'break_next_event':
            if not state.get('listenerMode'):
                raise ValueError('Break on next event requires a listener session')
            state['breakOnNextEvent'] = not state.get('breakOnNextEvent', False)
            return self.view(state)
        if state['status'] == 'listening':
            return self.view(state)
        if action == 'run_to':
            task_id = options.get('task_id') or state['frames'][-1]['taskId']
            target = next((task for task in state['project'].tasks if task.id == task_id), None)
            if not target or target.library_origin or not any(item.id == options.get('activity_id') for item in target.activities):
                raise ValueError('Select a run-to target in the debug project')
            options = {**options, 'task_id': task_id}
        return await self._drive(state, action, options)

    @instrument('mina.debug', lambda self, state, action, *_args, **_kwargs: {'mina.mode': 'debug', 'mina.debug.action': action},
                lambda self, state, *_args, **_kwargs: state.get('_brokerTraceCarrier') or {})
    async def _drive(self, state, action, options, *, check_entry=False):
        if state.get('_driver'):
            raise ValueError('The debugger is already executing. Pause it before stepping.')
        if state.get('pauseReason') == 'entry' and state.get('frames'):
            frame = state['frames'][-1]
            check_entry = (check_entry or (frame['taskId'], frame['activityId'], 'before') in state.get('breakpointRules', {})
                           or frame['activityId'] in state.get('breakpoints', ()))
        state['_driver'] = asyncio.current_task()
        state['status'] = 'running'
        trace = state['trace']
        if not trace.job:
            frame = state['frames'][0]
            task = next(task for task in state['project'].tasks if task.id == frame['taskId'])
            trace.open_job(frame, task)
            trace.set_thread(frame.get('threadId'), 'active')
        trace.resume()
        initial_depth = len(state['frames'])
        enter = action in ('step_in', 'jump_in')
        over = action == 'step_over'
        out = action in ('step_out', 'jump_out')
        state['_autoContinue'] = not (enter or over)
        state['_ignoreBreakpoints'] = action == 'continue_without_breakpoints'
        try:
            unhandled = state.pop('pendingUnhandled', None)
            if unhandled is not None:
                raise unhandled
            inspect_current = check_entry
            while state['status'] == 'running' and not state.get('stopRequested'):
                if state.pop('pauseRequested', False):
                    state.update(status='paused', pauseReason='user')
                    break
                frame = state['frames'][-1]
                if frame.pop('pendingSuccess', False):
                    task = frame['context']['_process']
                    listener_edges = frame.pop('pendingListenerEdges', None)
                    if listener_edges is None:
                        await self._follow_success(state, frame, task, self.current_activity(state))
                    else:
                        self._schedule_branches(state, frame, task, listener_edges)
                    self._settle_branches(state)
                    if out and state['status'] == 'running' and len(state['frames']) < initial_depth:
                        state.update(status='paused', pauseReason=action)
                    inspect_current = True
                    continue
                if inspect_current or action == 'run_to':
                    # Enter the activity's groups first so a breakpoint, its
                    # condition and the paused variables see loop/scope values.
                    if await self._enter_current_groups(state):
                        inspect_current = True
                        continue
                    current = self.current_activity(state)
                    if (current and action == 'run_to' and current.id == options['activity_id']
                            and state['frames'][-1]['taskId'] == options['task_id']):
                        state.update(status='paused', pauseReason=f'run-to:{current.id}')
                        break
                    if inspect_current and action != 'continue_without_breakpoints' and self._breakpoint_hit(state, current):
                        state['status'] = 'paused'
                        break
                await self.step(state, enter_subtask=enter)
                if state['status'] == 'running' and (enter or (over and len(state['frames']) <= initial_depth)
                                                     or (out and len(state['frames']) < initial_depth)):
                    while state['status'] == 'running' and state['frames'] and await self._enter_current_groups(state):
                        pass
                    if state['status'] == 'running':
                        state.update(status='paused', pauseReason=action)
                inspect_current = True
                if state['status'] == 'running':
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            if not state.get('stopRequested') and state['status'] == 'running':
                state.update(status='paused', pauseReason='interrupted')
            raise
        except Exception as exc:
            current = self.current_activity(state)
            state['logs'].append({'time': log_timestamp(), 'level': 'ERROR', 'message': WorkflowRuntime.error_text(exc), 'activityId': current.id if current else None})
            state['status'] = 'failed'
            state['pauseReason'] = None
            from .debug_http import finish_request
            finish_request(state,'HTTP debug execution failed')
        finally:
            state.pop('_driver', None)
            state.pop('_autoContinue', None)
            state.pop('_ignoreBreakpoints', None)
            if state['status'] != 'running':
                state.pop('pauseRequested', None)
            trace.suspend()
            if action == 'run_to' and state['status'] in ('completed', 'failed'):
                state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug', 'sessionId': state['id'],
                                      'activityId': options.get('activity_id'),
                                      'message': 'Run to Selected ended without reaching the selected activity'})
            if state['status'] in ('completed', 'failed'):
                await self._settle_event(state, state['status'] == 'completed')
                trace.finish_job(state['status'])
            if state['status'] == 'failed':
                if state['frames']:
                    root = state['frames'][0]['context']
                    try:
                        self._record_tracked_fields(state, root.get('_process'), root)
                    except Exception:  # tracked fields never change how a job ends
                        pass
                await self._rollback_open_groups(state)
                for frame in state['frames']:
                    context = frame['context']
                    context.pop('_jobVariables', None)
                    context.pop('_applicationVariables', None)
                    context.pop('_fileBatchCursors', None)
                    context.pop('formatCursors', None)
                    for name in declared_task_variables(context.get('_process')):
                        context['vars'].pop(name, None)
                    frame.pop('parallelStack', None)
            if state.get('listenerMode') and state['status'] == 'completed':
                self.rearm_listener(state)
            elif (state.get('listenerMode') and state['status'] == 'failed' and not state.get('oneShotEvent')
                  and not state.get('stopRequested')):
                # Like Run, one failed event job does not stop the listener:
                # keep the failure for inspection and wait for the next event.
                state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'listener',
                                      'message': 'Event job failed; the listener is waiting for the next event',
                                      'taskId': state.get('listenerTaskId'), 'sessionId': state['id']})
                state['lastJobStatus'] = 'failed'
                state['failedEventJobs'] = state.get('failedEventJobs', 0) + 1  # the listener loop slows down
                for frame in state['frames']:
                    transport = frame['context'].get('transport')
                    if transport is not None:
                        transport['eventFailed'] = True  # a held delivery is rejected, not acknowledged
                self.rearm_listener(state, complete_request=False)
            if state['status'] in ('failed', 'completed'):
                state.pop('applicationVariables', None)
        return self.view(state)

    async def stop(self, session_id: str):
        """Rollback open group resources and make a debug stop idempotent."""
        state = self.sessions.get(session_id)
        if not state: raise ValueError('Debug session not found')
        state['stopRequested'] = True
        from .debug_http import finish_request
        finish_request(state,'HTTP debug session stopped')
        state['status'] = 'stopping'
        state['pauseReason'] = 'stop'
        drivers = {state.get('_driver'), state.get('_testDriver')} - {None, asyncio.current_task()}
        for driver in drivers:
            driver.cancel()
        if drivers:
            await asyncio.wait(drivers, timeout=3)
        await self.runtime.release_delivery_scope(state['deliveryScope'])
        await self._rollback_open_groups(state)
        state['frames'].clear()
        state.pop('initial', None)
        state.pop('_brokerTraceCarrier', None)
        state.pop('applicationVariables', None)
        state['executionState'] = {'activities': {}, 'tasks': {}}
        for key in ('output', 'lastException', 'lastEvaluation', 'lastActivityTest'):
            state.pop(key, None)
        state['status'] = 'stopped'
        state['trace'].finish_job('stopped')
        message = f'Debug session stopped: {state["project"].name}'
        if not state['logs'] or state['logs'][-1].get('message') != message:
            state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'lifecycle', 'message': message, 'sessionId': session_id})
        return self.view(state)

    async def _rollback_open_groups(self, state):
        for frame in reversed(state['frames']):
            plans = state['groupPlans'].get(frame['taskId'], {})
            context = frame['context']
            while context.get('groupStack'):
                group_state = context['groupStack'].pop()
                if plan := plans.get(group_state['id']):
                    try:
                        await self.runtime._finish_group(group_state, plan, context, False)
                    except Exception as exc:
                        state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'lifecycle',
                                              'message': f'Resource cleanup warning: {exc}', 'sessionId': state['id']})
            context.get('jdbcTransactions', {}).clear()

    async def step(self, state: dict, enter_subtask=False):
        trace = state.get('_httpTraceContext')
        if trace is None:
            await self._step(state, enter_subtask)
            self._settle_branches(state)
            return
        from .http_policy import trace_context
        token = trace_context.set(trace)
        try:
            await self._step(state, enter_subtask)
            self._settle_branches(state)
        finally:
            trace_context.reset(token)

    async def _enter_current_groups(self, state: dict, *, routed=False) -> bool:
        """Enter the groups that start at the current activity, as Run does
        before executing it. Return True when execution moved elsewhere (a
        group was skipped, completed, forked or failed).

        Routed groups (parallel for each, scatter-gather, first successful,
        background) execute as a whole when entered, so they are entered only
        when the activity is stepped (``routed=True``), never just to inspect.
        """
        self._settle_branches(state)
        if not state['frames']:
            return False
        frame = state['frames'][-1]
        if frame.get('pendingSuccess'):
            return False
        task = self._task_index(state, frame['taskId'])[0]
        if task.id not in state['groupPlans']:
            state['groupPlans'][task.id] = self.runtime.compile_groups(task)
        plans = state['groupPlans'][task.id]
        ctx = frame['context']; ctx.setdefault('_process', task); ctx.setdefault('groupStack', []); ctx.setdefault('jdbcTransactions', {})
        pending_fault = frame.pop('pendingForkFault', None)
        if pending_fault is not None:
            # A parallel fork failed after all its branches settled.
            activity = next(item for item in task.activities if item.id == frame['activityId'])
            error, fault = pending_fault
            await self._propagate_fault(state, frame, task, activity, error, 0, fork_fault=fault)
            return True
        activity_id = frame['activityId']
        if not routed:
            active = {item['id'] for item in ctx['groupStack']}
            if any(plan['group'].type in ROUTED_GROUPS and plan['group'].id not in active
                   and activity_id in plan.get('entries', {plan.get('entry')}) for plan in plans.values()):
                return False
        try:
            entered = await self.runtime.enter_group_boundaries(activity_id, ctx, plans)
        except Exception as error:
            activity = next(item for item in task.activities if item.id == activity_id)
            await self._propagate_fault(state, frame, task, activity, error, 0, entering=True)
            return True
        if entered is None:
            await self._complete_frame(state, frame, task)
            return True
        if isinstance(entered, list):
            self._schedule_branches(state, frame, task, entered)
            return True
        if entered != activity_id:
            self._redirect(state, frame, entered, 'loop boundary')
            return True
        return False

    async def _step(self, state: dict, enter_subtask=False):
        if state.get('stopRequested'):
            state['status'] = 'stopped'
            return
        if not state['frames']: state['status'] = 'completed'; return
        if await self._enter_current_groups(state, routed=True):
            if '_mockOutput' in state:
                raise ValueError('Loop scheduling changed the current activity; supply mock output at its next pause')
            return
        frame = state['frames'][-1]; project = state['project']
        task, activities, _ = self._task_index(state, frame['taskId'])
        ctx = frame['context']
        activity = activities[frame['activityId']]
        # Like Run, a flow that goes round in circles ends. Each branch and Sub Task counts its own steps.
        counter, passes = (frame.get('parallelStack') or [frame])[-1], ctx.get('_loopIterations', 0)
        part = counter.get('current')
        counted = counter['steps'][2] + 1 if counter.get('steps', ())[:2] == (part, passes) else 1
        counter['steps'] = (part, passes, counted)
        if counted > self.runtime.step_limit(task):
            await self._propagate_fault(state, frame, task, activity, MinaFault(
                'Execution step limit exceeded; check loop conditions', fault_type='GROUP_ITERATION_LIMIT'), 0, final=True)
            return
        if '_mockOutput' in state and state.get('_mockActivityId') != activity.id:
            raise ValueError('Loop scheduling changed the current activity; supply mock output at its next pause')
        location = self._log_location(state, frame, activity)
        state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'activity', 'message': f'Activity started: {task.name} / {activity.name}', **location, 'activityType': activity.type, 'operation': activity.config.get('operation') or activity.type})
        activity_started = perf_counter()
        trace = state['trace']
        trace.event(frame, 'activity_start', activityId=activity.id, activityName=activity.name)
        activity_input = ctx['last']
        variables_before = dict(ctx['vars'])
        suite_mock = None if '_mockOutput' in state else self._suite_mock(state, frame['taskId'], activity)
        mocked = '_mockOutput' in state or suite_mock is not None
        try:
            if suite_mock is not None:
                if 'error' in suite_mock:
                    raise suite_mock['error']
                if 'fault' in suite_mock:
                    raise mock_fault(suite_mock['fault'], MinaFault)
                state['_mockOutput'] = deepcopy(suite_mock['output'])
                state['_mockActivityId'] = activity.id
                state['_mockSource'] = suite_mock['source']
            if self.step_into_calls and activity.type == 'call_task' and not mocked:
                ctx['context']['activityId'] = activity.id
                config = await self.runtime.resolve_execution_config(activity, ctx)
                dynamic_id = config.get('dynamicTaskId', '')
                target_id = str(dynamic_id or config.get('taskId') or '').strip()
                target = find_subtask(project.tasks, target_id, caller_id=task.id)
                if (target and target.kind == 'subtask' and not target.library_origin
                        and not self.runtime.as_bool(config.get('spawn')) and self._steppable_call(activity, ctx)):
                    check_nested_calls(len(state['frames']), target)
                    incoming = {edge.target for edge in target.transitions}
                    starter = next((item for item in target.activities if item.type == 'start'), None)
                    if starter is None:
                        starter = next(item for item in target.activities if item.id not in incoming)
                    if target.id not in state['groupPlans']:
                        try:
                            state['groupPlans'][target.id] = self.runtime.compile_groups(target)
                        except MinaFault as error:  # like Run, the call fails and its caller may handle it
                            raise self._subtask_fault(error, target) from error
                    values = ctx.get('_resolvedActivityInputs', {}).get(activity.id, {})
                    fallback = ctx['last'] if isinstance(ctx['last'], dict) else {'value': ctx['last']}
                    task_properties, values, call_mappings, problems = call_properties(values, config.get('inputMappings'))
                    for problem in problems:
                        state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'call', 'message': f'{activity.name}: {problem}', **location})
                    mapped = mapped_boundary(values, 'payload', fallback, call_mappings)
                    ctx.pop('_passedPayload', None)  # the Sub Task may receive the payload itself
                    child_context = {**ctx, 'input': mapped, 'last': mapped, 'vars': initial_task_variables(target, project.schemas), 'context': {'taskId': target.id, 'activityId': starter.id, 'correlationId': correlation_for(mapped, ctx['context'].get('correlationId') or state['id']), 'environment': state['environment'], 'debugSessionId': state['id'], 'executionId': state['id'], 'runId': state['id'], **application_identity(project)}, '_process': target, 'groupStack': [], '_shadowedTaskVariables': set(), 'jdbcTransactions': ctx.setdefault('jdbcTransactions', {}), 'formatCursors': {}}
                    child_context['context']['properties'] = task_properties
                    child_context['_iterationFocus'] = {}
                    child_context['_fileBatchCursors'] = {}
                    call_state, baseline = self.runtime.fork_call_outputs(ctx)
                    child_context.update(call_state)
                    self.runtime.begin_task_outputs(target, mapped, child_context['activities'], child_context['tasks'])
                    child_context['_resolvedActivityInputs'] = {}
                    child_context.pop('_activityMetadata', None)
                    state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'call', 'message': f'Entering Sub Task: {target.name}', **location, 'calledTaskId': target.id})
                    attach(state, input=mapped)
                    child_thread = trace.new_thread('subtask', target, starter.id, frame.get('threadId'))
                    trace.event(frame, 'call', activityId=activity.id, targetTaskId=target.id,
                                targetActivityId=starter.id, targetThreadId=child_thread)
                    trace.set_thread(frame.get('threadId'), 'waiting')
                    trace.set_thread(child_thread, 'active')
                    state['frames'].append({'taskId': target.id, 'activityId': starter.id, 'context': child_context,
                                            'threadId': child_thread, 'callInput': mapped,
                                            'callBaseline': baseline,
                                            'callSetupMs': (perf_counter() - activity_started) * 1000})
                    if enter_subtask:
                        state.update(status='paused', pauseReason='step-in')
                    return
                if target is not None:
                    self._warn_call_runs_as_one_step(state, activity, target, config, location)
            ctx['context']['activityId'] = activity.id
            if mocked:
                ctx['last'] = state.pop('_mockOutput')
                if suite_mock is not None:
                    state.pop('_mockActivityId', None)
                source = state.pop('_mockSource', None)
                state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'debug',
                                     'message': f'{source}: {activity.name}' if source else f'Mock output supplied: {activity.name}',
                                     **location})
            else:
                token = _activity_log_context.set(location)
                try:
                    ctx['last'] = await self.runtime.execute_with_policy(activity, ctx)
                finally:
                    _activity_log_context.reset(token)
        except Exception as exc:
            duration = (perf_counter() - activity_started) * 1000
            timing_scope = 'call_setup' if activity.type == 'call_task' else None
            await self._propagate_fault(state, frame, task, activity, exc, duration, timing_scope)
            return
        duration = round((perf_counter() - activity_started) * 1000, 3)
        trace.activity(frame, activity, 'mocked' if mocked else 'completed', duration)
        state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'activity', 'message': f'Activity completed: {task.name} / {activity.name} in {duration:.3f} ms', **location, 'activityType': activity.type, 'durationMs': duration})
        if activity.type in ('ems', 'jms', 'pubsub') and isinstance(ctx['last'], dict):
            timing = publish_phases(ctx['last'].get('publishTiming'))
            if timing:
                state['logs'][-1]['publishTiming'] = timing
                breakdown = ', '.join(f'{PUBLISH_PHASES[key]} {value:.3f} ms' for key, value in timing.items() if key != 'totalMs')
                state['logs'][-1]['message'] += f' ({breakdown})'
        attach(state, input=step_input(activity, ctx, activity_input), configuration=configuration(activity, project), output=ctx['last'],
               variables=changed_variables(variables_before, ctx['vars']))
        self.runtime.record_activity_output(activity, ctx['last'], ctx, activity_input)
        await self._after_success(state, frame, task, activity)

    def _warn_call_runs_as_one_step(self, state, activity, target, config, location):
        """A breakpoint in a Sub Task that this call runs as one step cannot pause; say why once."""
        target_ids = {item.id for item in target.activities}
        if not (any(key[0] == target.id for key in state.get('breakpointRules', {}))
                or target_ids & set(state.get('breakpoints', ()))):
            return
        warned = state.setdefault('_breakpointWarnings', set())
        key = ('call', activity.id, target.id)
        if key in warned:
            return
        warned.add(key)
        if target.library_origin:
            reason = 'it is a library task'
        elif self.runtime.as_bool(config.get('spawn')):
            reason = 'the call is set to spawn'
        else:
            reason = 'the call has retry, a circuit breaker, an error policy, payload logging or a declared output variable'
        state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug', **location,
                              'message': f'{activity.name} runs {target.name} as one step because {reason}; '
                                         f'breakpoints inside {target.name} will not pause for this call'})

    def _steppable_call(self, activity, ctx) -> bool:
        """Step into a Call Task only when Run would call it exactly once.

        Retries, a circuit breaker, an error policy (continue / ignore / error
        variable) and an output variable that names a declared Task Variable
        are applied by ``execute_with_policy`` around the whole Sub Task. Such
        calls run as one step so Debug produces the same result as Run.
        """
        config = activity.config
        output_name = config.get('outputName')
        if output_name and output_name in declared_task_variables(ctx.get('_process')) - shadowed_task_variables(ctx):
            return False
        try:
            policy = self.runtime.resolve(config.get('errorPolicy', {}), ctx)
            policy = policy if isinstance(policy, dict) else {}
            if policy.get('action') in ('continue', 'ignore') or policy.get('outputVariable'):
                return False
            outbound = self.runtime.is_outbound(activity)
            advanced = resolve_advanced_settings(config.get('advanced') or {}, ctx.get('properties', {}), outbound, policy,
                                                 lambda value: self.runtime.resolve(value, ctx),
                                                 inherit_enabled=activity.type != 'basic')
            if RetryPlan(outbound, advanced, policy).count or CircuitPlan(activity.type, config.get('operation', ''), advanced).enabled:
                return False
            return not self.runtime.as_bool(advanced.get('logPayload', False))
        except Exception:
            return False  # execute_with_policy reports the configuration fault

    @staticmethod
    def _subtask_fault(error, task):
        """The fault a caller sees when a Sub Task fails, exactly as Run raises it."""
        fault = getattr(error, 'fault', None) if isinstance(error, ParallelBranchFault) else None
        if not fault:
            fault = WorkflowRuntime.fault_payload(error, '')
        if not isinstance(fault, dict) or not fault.get('message'):
            return MinaFault(f'Sub Task {task.name} failed', fault_type='SUBTASK_ERROR')
        details = fault.get('details')
        return MinaFault(str(fault['message']), fault_type=str(fault.get('type') or 'SUBTASK_ERROR'),
                         code=str(fault.get('code') or ''), details=details if isinstance(details, dict) else {},
                         cause=fault.get('cause'))

    async def _propagate_fault(self, state, frame, task, activity, error, duration, timing_scope=None, *, fork_fault=None,
                               boundary=False, entering=False, final=False):
        """Route a fault in the current frame, then unwind Sub Task frames until handled.

        ``final`` faults end the branch or task they happen in; only its caller may handle them.
        ``entering`` faults come from a loop that starts at the activity, not from the activity.
        """
        trace = state['trace']
        project = state['project']
        while not await self._handle_fault(state, frame, task, activity, error, duration, timing_scope, fork_fault=fork_fault,
                                           boundary=boundary, entering=entering, final=final):
            fork_fault = None
            boundary = entering = final = False
            if len(state['frames']) == 1:
                if (state.get('pauseOnError') and state.get('pauseOnUnhandled') and not state.get('_ignoreBreakpoints')
                        and self._error_type_selected(state, WorkflowRuntime.fault_payload(error, activity.id))):
                    # Like a Studio debugger's uncaught-exception stop: suspend on
                    # the failing activity so its variables can be inspected; the
                    # next Continue or Step fails the job exactly as Run would.
                    state['pendingUnhandled'] = error
                    state.update(status='paused', pauseReason='unhandled-exception')
                    state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'debug',
                                          'message': f'Paused on unhandled error in {activity.name}; '
                                                     'Continue or Step to fail the job',
                                          **self._log_location(state, frame, activity)})
                    return
                raise error
            failed = state['frames'].pop()
            self._fail_frame_threads(trace, failed)
            failed_task = task
            frame = state['frames'][-1]
            self.runtime.publish_call_outputs(frame['context'], failed['context'], failed['callBaseline'])
            trace.set_thread(frame.get('threadId'), 'active')
            task = next(item for item in project.tasks if item.id == frame['taskId'])
            activity = next(item for item in task.activities if item.id == frame['activityId'])
            trace.event(frame, 'return', activityId=activity.id, targetThreadId=failed.get('threadId'), outcome='failed')
            duration = failed['callSetupMs']
            timing_scope = 'call_setup'
            error = self._subtask_fault(error, failed_task)

    async def _recover_branch_fault(self, ctx, plans, fault, depth):
        """Group recovery limited to the groups entered inside the failed branch."""
        stack = ctx.get('groupStack') or []
        inner = stack[depth:]
        if not inner:
            return None
        del stack[depth:]
        ctx['groupStack'] = inner
        try:
            return await self.runtime.recover_group_fault(ctx, plans, fault)
        finally:
            ctx['groupStack'] = stack
            stack.extend(inner)

    async def _handle_fault(self, state, frame, task, activity, error, duration, timing_scope=None, *, fork_fault=None,
                            boundary=False, entering=False, final=False):
        trace = state['trace']
        ctx = frame['context']
        plans = state['groupPlans'][task.id]
        if final:
            depth = frame['parallelStack'][-1]['groupDepth'] if frame.get('parallelStack') else 0
            while len(ctx.get('groupStack') or ()) > depth:
                group = ctx['groupStack'].pop()
                await self.runtime._finish_group(group, plans[group['id']], ctx, False)
            fault, edge = self.runtime.fault_payload(error, activity.id), None
        elif boundary:
            # The activity completed; leaving it failed. Its output stays and its
            # error transition does not apply (as in Run's route_boundary_fault).
            fault, edge = self.runtime.fault_payload(error, activity.id), None
            state['logs'].append({'time': log_timestamp(), 'level': 'ERROR', 'kind': 'transition',
                                  'message': f'Transition failed: {task.name} / {activity.name}: {WorkflowRuntime.error_text(error)}',
                                  **self._log_location(state, frame, activity), 'faultType': fault['type']})
        elif fork_fault is None:
            trace.activity(frame, activity, 'failed', duration)
            state['logs'].append({'time': log_timestamp(), 'level': 'ERROR', 'kind': 'activity', 'message': f'Activity failed: {task.name} / {activity.name} in {duration:.3f} ms: {WorkflowRuntime.error_text(error)}', **self._log_location(state, frame, activity), 'activityType': activity.type, 'durationMs': round(duration, 3), **({'timingScope': timing_scope} if timing_scope else {})})
            given = step_input(activity, ctx, ctx.get('last'))
            self.runtime.forget_activity_output(activity.id, ctx)
            fault = self.runtime.fault_payload(error, activity.id)
            attach(state, input=given, configuration=configuration(activity, state['project']),
                   error={key: value for key, value in fault.items() if key not in ('stackTrace', 'activityId') and value not in (None, '', {})})
            edge = next((edge for edge in task.transitions if edge.source == activity.id and edge.type == 'error'
                         and (not entering or self.runtime.leads_out_of_failed_group(edge, ctx, plans))), None)
        else:
            # Run routes a failed fork once: group recovery, then the process Catch.
            fault, edge = fork_fault, None
        state['lastException'] = fault
        self.runtime.record_execution_fault(ctx, fault)
        target = await self.runtime.leave_group_boundaries(activity.id, edge.target, ctx, plans, success=False) if edge else None
        if target:
            self._schedule_branches(state, frame, task, [edge], target)
        elif fork_fault is None and frame.get('parallelStack'):
            block = frame['parallelStack'][-1]
            target = await self._recover_branch_fault(ctx, plans, fault, block['groupDepth'])
            if target:
                self._redirect(state, frame, target, 'loop fault handler')
            else:
                # The branch failed. Like Run, its siblings still run to
                # completion; the first failure is then routed at the fork.
                block.setdefault('fault', self._branch_fault(frame, block, error, fault))
                self._advance_parallel(state, frame, failed=True)
                target = True
        else:
            target = await self.runtime.recover_group_fault(ctx, plans, fault)
            if target:
                self._redirect(state, frame, target, 'loop fault handler')
        if not target and not final:
            caught = self.runtime.route_catch(task.activities, ctx, fault)
            if caught:
                target = caught.id
                self._redirect(state, frame, target, 'task catch')
        pause_on_error = bool(state.get('pauseOnError')) and self._error_type_selected(state, fault)
        if target and (pause_on_error or not state.get('_autoContinue')):
            state.update(status='paused', pauseReason='exception' if pause_on_error else 'step')
        return bool(target)

    @staticmethod
    def _fail_frame_threads(trace, frame):
        trace.set_thread(frame.get('threadId'), 'failed')
        pending = []
        for block in frame.get('parallelStack') or []:
            trace.set_thread(block['threadId'], 'failed')
            pending.extend(block['pending'])
        while pending:
            part = pending.pop()
            trace.set_thread(part['thread'], 'skipped')
            pending.extend(part.get('branches', []))

    async def _after_success(self, state, frame, task, activity):
        if self._breakpoint_hit(state, activity, frame, 'after'):
            frame['pendingSuccess'] = True
            state['status'] = 'paused'
            return
        await self._follow_success(state, frame, task, activity)

    async def _follow_success(self, state, frame, task, activity):
        ctx = frame['context']
        plans = state['groupPlans'][task.id]
        outgoing = self._task_index(state, task.id)[2].get(activity.id, [])
        try:
            edges = [] if activity.type in ('end', 'http_response') else self.runtime.select_group_transitions(
                self.runtime.eligible_success_transitions(outgoing, ctx), ctx, plans)
            target = await self.runtime.leave_group_for_transitions(activity.id, edges, ctx, plans)
        except Exception as error:
            # A transition condition, a loop condition, an iteration limit or a
            # JDBC commit failed after the activity completed: like Run, route it
            # to the enclosing group handlers, then the task Catch.
            await self._propagate_fault(state, frame, task, activity, error, 0, boundary=True)
            return
        if outgoing and activity.type not in ('end', 'http_response'):
            self._log_transition(state, frame, task, activity, outgoing, edges)
        if target is None:
            await self._complete_frame(state, frame, task)
            return
        if edges:
            self._schedule_branches(state, frame, task, edges, target)
        else:
            self._redirect(state, frame, target, 'loop pass')

    def _log_transition(self, state, frame, task, activity, outgoing, taken):
        state['logs'].append({'time': log_timestamp(), 'level': 'DEBUG', 'kind': 'transition',
                              'message': transition_text(task, activity, outgoing, taken), **self._log_location(state, frame, activity)})

    async def _complete_frame(self, state, frame, task):
        if self._advance_parallel(state, frame, terminal=True):
            return
        trace = state['trace']
        trace.set_thread(frame.get('threadId'), 'completed')
        completed = state['frames'].pop()
        output = completed['context']['last']
        # Run publishes a non-object task result as {"result": value}; a caller
        # and the job output must see the same shape in Debug.
        if not isinstance(output, dict):
            output = {'result': output}
        completed['context']['tasks'].setdefault(task.id, {'activities': {}})['output'] = output
        project = state['project']
        if not state['frames']:
            state.update(output=output, status='completed', pauseReason=None)
            tracked = self._record_tracked_fields(state, task, completed['context'])
            state['logs'].append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'lifecycle', 'message': f'Debug job completed: {project.name} / {task.name}', **self._log_location(state, completed), **tracked})
            attach(state, output=output)
            return
        parent = state['frames'][-1]
        self.runtime.publish_call_outputs(parent['context'], completed['context'], completed['callBaseline'])
        parent['context']['last'] = output
        parent_task, parent_activities, _ = self._task_index(state, parent['taskId'])
        call = parent_activities[parent['activityId']]
        if output_name := call.config.get('outputName'):
            parent['context']['vars'][output_name] = output
        trace.set_thread(parent.get('threadId'), 'active')
        trace.event(parent, 'return', activityId=call.id, targetThreadId=completed.get('threadId'), outcome='completed')
        duration = round(completed['callSetupMs'], 3)
        trace.activity(parent, call, 'completed', duration)
        state['logs'].append({
            'time': log_timestamp(), 'level': 'INFO', 'kind': 'activity',
            'message': f'Activity completed: {parent_task.name} / {call.name} (call setup {duration:.3f} ms)',
            **self._log_location(state, parent, call), 'activityType': call.type,
            'durationMs': duration, 'timingScope': 'call_setup',
        })
        attach(state, input=completed['callInput'], output=output)
        parent['context']['_activityMetadata'] = {'calledTaskId': task.id}
        self.runtime.record_activity_output(call, output, parent['context'], completed['callInput'])
        await self._after_success(state, parent, parent_task, call)

    @staticmethod
    def _record_tracked_fields(state, task, ctx) -> dict:
        """Evaluate the root task's tracked fields like Run does when the job ends."""
        state.pop('trackedFields', None)
        if not getattr(task, 'tracked_fields', None):
            return {}
        fields, problems = evaluate_tracked_fields(task.tracked_fields, ctx)
        for problem in problems:
            state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'tracking', 'message': problem, 'taskId': task.id})
        if fields:
            state['trackedFields'] = fields
        return {'taskId': task.id, 'trackedFields': fields} if fields else {}

    @staticmethod
    def _task_index(state, task_id):
        """(task, activities by id, outgoing transitions by source) for a session task.

        Stepping looked these up with linear scans on every step, which made
        large tasks quadratic in Debug. A session's project never changes.
        """
        cache = state.setdefault('_taskIndex', {})
        entry = cache.get(task_id)
        # Rebuild when the task's activity or transition lists were edited in
        # place (an O(1) check); a cached index must never hide a new step.
        if entry is not None and entry[3] != (id(entry[0].activities), len(entry[0].activities),
                                              id(entry[0].transitions), len(entry[0].transitions)):
            entry = None
        if entry is None:
            task = next(item for item in state['project'].tasks if item.id == task_id)
            outgoing = {}
            for edge in task.transitions:
                outgoing.setdefault(edge.source, []).append(edge)
            shape = (id(task.activities), len(task.activities), id(task.transitions), len(task.transitions))
            entry = cache[task_id] = (task, {item.id: item for item in task.activities}, outgoing, shape)
        return entry[:3]

    def current_activity(self, state):
        if not state['frames']: return None
        frame = state['frames'][-1]
        return self._task_index(state, frame['taskId'])[1].get(frame['activityId'])

    @staticmethod
    def pause_token(state):
        # Listener delivery, watches and shared state can change independently
        # of a debugger command and must keep refreshing while paused.
        if (state['status'] != 'paused' or state.get('listenerMode') or state.get('watches')
                or state.get('_testing') or state.get('_driver') or state['project'].shared_variables):
            return None
        logs = state['logs']
        return f"{state['id']}.{state.get('_revision', 0)}.{len(logs) + getattr(logs, 'dropped', 0)}"

    @staticmethod
    def state_token(state):
        """Names what ``view`` shows while nothing runs, or is None when it can change without a trace.

        A job can leave many megabytes of outputs. A client that sends this token back
        gets them once, not with every refresh.
        """
        if (state['status'] == 'running' or state.get('watches') or state.get('_testing') or state.get('_driver')
                or state['project'].shared_variables):
            return None
        logs = state['logs']
        seen = (state['id'], state['status'], state.get('_revision', 0), len(logs) + getattr(logs, 'dropped', 0),
                state['trace'].sequence, state.get('pauseReason'), state.get('pauseRequested'), state.get('breakOnNextEvent'),
                state.get('lastJobStatus'), state.get('endpoints'))
        return hashlib.sha256(repr(seen).encode('utf-8', 'replace')).hexdigest()[:24]

    def view(self, state):
        if isinstance(state.get('logs'),_DebugLogs):state['logEntriesDropped']=state['logs'].dropped
        excess=max(0,len(state.get('logs',[]))-self.log_limit)
        if excess:
            del state['logs'][:excess]
            state['logEntriesDropped']=state.get('logEntriesDropped',0)+excess
        self._prune_history(state.get('id'))
        current = self.current_activity(state)
        execution_state = (state['frames'][-1]['context'] if state.get('frames') and state['status'] != 'listening'
                           else state.get('executionState', {}))
        group_stack = state['frames'][-1]['context'].get('groupStack', []) if state.get('frames') else []
        active_ids = []
        for frame in state.get('frames', []):
            if frame.get('activityId'): active_ids.append(frame['activityId'])
            active_ids.extend(frame.get('parallelQueue') or [])
            for block in frame.get('parallelStack') or []:
                pending = list(block['pending'])
                while pending:
                    part = pending.pop()
                    if 'edge' in part: active_ids.append(part['edge'].target)
                    else: pending.extend(part['branches'])
        frame = state['frames'][-1] if state.get('frames') else None
        ctx = frame.get('context', {}) if frame else {}
        task_variables = []
        shared_variables = {'application': {}, 'job': {}}
        if frame and state['status'] in ('paused', 'running', 'listening'):
            origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
            if not origin:
                shared_variables = self.runtime.shared_variables.snapshot(
                    ctx['_applicationVariables'], ctx['_variableEnvironment'], None,
                    ctx['_jobVariables'] if state['status'] in ('paused', 'running') else None,
                    state['project'].shared_variables)
        if frame and state['status'] in ('paused', 'running'):
            shadowed = shadowed_task_variables(ctx)
            task_variables = [
                {'name': variable.name, 'dataType': variable.data_type, 'schemaId': variable.schema_id,
                 'schemaRoot': variable.schema_root, 'value': deepcopy(ctx['vars'][variable.name])}
                for variable in getattr(ctx.get('_process'), 'task_variables', ())
                if variable.name in ctx['vars'] and variable.name not in shadowed
            ]
        # Business keys: live while the job is paused or running, then the values recorded when it ended.
        tracked_fields = state.get('trackedFields') or []
        if frame and state['status'] in ('paused', 'running'):
            root = state['frames'][0]['context']
            if getattr(root.get('_process'), 'tracked_fields', None):
                try:
                    tracked_fields = evaluate_tracked_fields(root['_process'].tracked_fields, root)[0]
                except Exception:
                    tracked_fields = []
        watch_values = []
        # Keep testing results separate from the actual workflow outputs.
        for expression in state.get('watches', []):
            try: watch_values.append({'expression': expression, 'value': self._evaluate(expression, ctx)})
            except Exception as exc: watch_values.append({'expression': expression, 'error': str(exc)})
        return {**({'trackedFields': tracked_fields} if tracked_fields else {}), 'pauseToken': self.pause_token(state), 'stateToken': self.state_token(state), 'taskVariables': task_variables, 'sharedVariables': shared_variables, 'metrics': state['trace'].summary(), 'recentTransitions': list(dict.fromkeys(state['trace'].recent_edges)),
                'pausePhase': 'after' if frame and frame.get('pendingSuccess') else 'before' if state['status'] == 'paused' else None,
                'breakpointHits': [{'task_id': task_id, 'activity_id': activity_id, 'phase': phase, 'count': count}
                                   for (task_id, activity_id, phase), count in state.get('breakpointHits', {}).items()],
                'activeThreadId': frame.get('threadId') if frame and state['status'] in ('paused', 'running') else None,
                'entryTaskId': state['entryTaskId'], 'listenerMode': state['listenerMode'], 'breakOnNextEvent': state.get('breakOnNextEvent', False),
                'pauseRequested': state.get('pauseRequested', False),
                'pauseErrorTypes': state.get('pauseErrorTypes', []),
                **({'debugMocks': {'label': state.get('mockLabel'), 'activities': len(state['suiteMocks']),
                                   'mockOnly': bool(state.get('mockOnly')),
                                   'used': sum(state.get('suiteMockCounts', {}).values())}} if state.get('suiteMocks') else {}),
                'lastActivityTest': state.get('lastActivityTest'), 'testHistory': state.get('testHistory', []), 'sessionId': state['id'], 'status': state['status'], 'pauseReason': state.get('pauseReason'), 'lastJobStatus': state.get('lastJobStatus'), 'currentActivityId': current.id if current else None, 'currentActivityIds': list(dict.fromkeys(active_ids)), 'currentTaskId': state['frames'][-1]['taskId'] if state['frames'] else None, 'currentGroupIds': [item['id'] for item in group_stack], 'groupIterations': {item['id']: item.get('iteration', 0) for item in group_stack}, 'callStack': [{'taskId': frame['taskId'], 'activityId': frame['activityId'], 'groupIds': [item['id'] for item in frame['context'].get('groupStack', [])]} for frame in state['frames']], 'logs': state['logs'], 'logEntriesDropped':state.get('logEntriesDropped',0), 'output': state.get('output', {}), 'activityOutputs': execution_state.get('activities', {}), 'taskOutputs': execution_state.get('tasks', {}), 'endpoints': state.get('endpoints', []), 'breakpoints': sorted(state.get('breakpoints', set())), 'breakpointConditions': state.get('breakpointConditions', {}), 'pauseOnError': state.get('pauseOnError', True), 'watches': state.get('watches', []), 'watchValues': watch_values, 'variables': {'input': ctx.get('input', {}), 'last': ctx.get('last', {}), 'vars': ctx.get('vars', {}), 'context': ctx.get('context', {})}, 'lastException': state.get('lastException'), 'lastEvaluation': state.get('lastEvaluation')}
