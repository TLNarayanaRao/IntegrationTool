"""Derive isolated fault tests from the generated Router's accepted paths."""
import json
import re

from .faults import configured_fault
from .retry_policy import (CircuitPlan, RetryPlan, RetryConfigurationError, outbound_activity,
                           resolve_advanced_settings, retry_boolean)


def configure_retry_options(proposal, use_properties, deadline):
    from .models import Project
    project = proposal['project']
    rows = {}
    for task in project['tasks']:
        if task['name'] != 'Publication':
            continue
        for item in task['activities']:
            advanced = item['config'].get('advanced', {})
            if not advanced.get('retryEnabled'):
                continue
            if deadline:
                advanced['retryMaxElapsedSeconds'] = deadline
            for field, value in list(advanced.items()):
                if field not in ('retryCount', 'retryIntervalSeconds', 'retryMaxElapsedSeconds', 'retryEnabled',
                                 'retryBackoff', 'retryFaultTypes') or '${' in str(value):
                    continue
                name = 'publication.' + field
                if name in rows and rows[name]['value'] != value:
                    raise ValueError('Use one set of publication retry defaults per generated project.')
                dtype = 'boolean' if isinstance(value, bool) else 'integer' if isinstance(value, int) else 'string'
                rows[name] = {'key': name, 'data_type': dtype, 'value': value}
                if use_properties:
                    advanced[field] = '${properties.' + name + '}'
    if not rows:
        raise ValueError('Specify a publication retry count and an outbound activity before setting retry options.')
    if use_properties:
        project.setdefault('properties', Project(id='preview', name='preview').model_dump()['properties'])
        for values in project['properties'].values():
            values.extend(rows.values())
        proposal['planningDecisions'].append('Publication uses publication.retry properties. Tests assert the generated defaults.')


def retry_profile(item, project=None, inputs=None):
    """Resolve only literal fixture paths. Never execute expressions from a design."""
    config = item['config']
    project = project or {}
    env = project.get('active_environment', 'local')
    props = {p['key']: p['value'] for p in project.get('properties', {}).get(env, [])
             if p.get('data_type') != 'password'}

    def resolve(value):
        if not isinstance(value, str) or '${' not in value:
            return value
        match = re.fullmatch(r'\$\{(properties|input)\.([^{}]+)\}', value.strip())
        if not match:
            raise RetryConfigurationError('Unresolved retry expression')
        data = props if match[1] == 'properties' else inputs
        name = match[2]
        if isinstance(data, dict) and name in data:
            return data[name]
        for part in name.split('.'):
            if not isinstance(data, dict) or part not in data:
                raise RetryConfigurationError('Missing retry property')
            data = data[part]
        return data

    kind, op = item['type'], config.get('operation', '')
    outbound = outbound_activity(kind, op)
    try:
        policy = {k: resolve(v) for k, v in (config.get('errorPolicy') or {}).items()
                  if k.startswith('retry') or k == 'action'}
        raw = {k: v for k, v in (config.get('advanced') or {}).items() if k.startswith(('retry', 'circuit'))}
        advanced = resolve_advanced_settings(raw, props, outbound, policy, resolve, inherit_enabled=kind != 'basic')
        plan = RetryPlan(outbound, advanced, policy)
        circuit = CircuitPlan(kind, op, advanced)
    except (RetryConfigurationError, TypeError, ValueError):
        return None
    if plan.elapsed_limit and plan.count:
        total = 0
        for n in range(plan.count):
            total += min(plan.maximum, plan.interval * (2 ** n if plan.backoff == 'exponential' else 1))
            if total >= plan.elapsed_limit:
                if plan.jitter and total / 2 < plan.elapsed_limit:
                    return None
                plan.count = n
                break
    if circuit.enabled and circuit.threshold <= plan.count:
        # The circuit may open before a subsequent invocation, depending on
        # cooldown and fault selection. Do not claim a deterministic count.
        return None
    return plan


def catches_all(config):
    """Mirror runtime.route_catch: an unset Catch All means "all" only without a type or code filter."""
    if config.get('catchAll') in (None, ''):
        return not (config.get('errorType') or config.get('errorCode'))
    return retry_boolean(config['catchAll'])


def rethrown_fault(config, kind, code):
    """The fault a Throw raises. A mapped ${catch.type}/${catch.code} keeps the caught value."""
    mappings = config.get('inputMappings') or {}
    mapped = {field: isinstance(mappings.get(field), str) and re.fullmatch(r'\$\{[^{}]+\.' + field + r'\}', mappings[field].strip())
              for field in ('type', 'code')}
    error = configured_fault({key: value for key, value in config.items() if key != 'inputMappings'})
    return (kind if mapped['type'] and not config.get('errorType') else error.fault_type,
            code if mapped['code'] else error.code)


def exception_path(tasks, target, callers, fault):
    """Follow first error edges, typed catches before Catch All, and linear handler chains."""
    kind, code = fault['type'], fault['code']
    path = []
    for origin in [target, *callers]:
        task = tasks[origin[0]]
        nodes = {a['id']: a for a in task['activities']}
        current = origin[1]
        used = set()
        failing = True
        while True:
            edges = [e for e in task['transitions'] if e['source'] == current]
            if failing:
                dest = next((e['target'] for e in edges if e['type'] == 'error'), None)
                if not dest:
                    # runtime.route_catch tries every specific Catch before any Catch All.
                    handlers = [node for node in nodes.values() if node['type'] == 'catch' and node['id'] not in used]
                    for node in sorted(handlers, key=lambda node: catches_all(node['config'])):
                        cfg = node['config']
                        if (catches_all(cfg) or (cfg.get('errorType') and cfg['errorType'] == kind)
                                or cfg.get('errorCode') and str(cfg['errorCode']) == code):
                            dest = node['id']
                            used.add(dest)
                            break
                if not dest:
                    break
            else:
                success = [e for e in edges if e['type'] != 'error']
                if len(success) != 1 or success[0]['type'] != 'success':
                    return None
                dest = success[0]['target']
            current = dest
            if (origin[0], current) in path:
                return None
            path.append((origin[0], current))
            node = nodes[current]
            if node['type'] in ('end', 'http_response'):
                return path, 'completed'
            failing = node['type'] in ('throw', 'rethrow')
            if node['type'] == 'throw':
                kind, code = rethrown_fault(node['config'], kind, code)
        # Call Sub Task passes the child's own fault to the caller. A protected
        # library task reports only LibraryTaskException (runtime.py call_task).
        if task.get('library_origin'):
            kind, code = 'LibraryTaskException', ''
    return path, 'failed'


def simulated_fault(name='ConnectionError'):
    if name.isdigit():
        kind, code = 'HttpError', name
    elif name == 'HttpError':
        kind, code = name, '503'
    else:
        kind, code = name, 'TIMEOUT' if name == 'TimeoutError' else 'UNAVAILABLE'
    return {'type': kind, 'code': code, 'message': 'Synthetic delivery outage'}


def resilience_cases(project, baselines, decisions):
    tasks = {t['id']: t for t in project['tasks']}
    activities = {(t['id'], a['id']): a for t in tasks.values() for a in t['activities']}

    def ref(key, **extra):
        return {'task': key[0], 'activity': key[1], **extra}

    def key(row):
        return row['task'], row['activity']

    seen = set()
    for outcome, base in baselines:
        router = tasks[base['task']]
        path = list(map(key, base['verifyOrder']))
        signature = (outcome, tuple(path))
        if signature in seen:
            continue
        seen.add(signature)
        mocks = {key(row): row for row in base['mocks']}
        handlers = [(router['id'], a['id']) for a in router['activities'] if a['type'] == 'catch']
        if outcome != 'accepted':
            # Filtering and validation are successful business decisions. The
            # Router settles these messages without entering Publication.
            confirmations = [k for k in path if k[0] == router['id'] and k != path[0]]
            if confirmations:
                yield {**base, 'name': (base['name'] + ' · confirm without publishing')[:120],
                       'verify': base['verify'] + [ref(k, times=1) for k in confirmations]
                                 + [ref(k, times=0) for k in handlers]}
            continue
        # Include parser failures before Main, plus connector and mapping failures
        # inside the called stages. Publication destinations already reflect branch selection.
        steps = [(router['id'], a['id']) for a in router['activities']
                 if a['config'].get('operation') in ('parse', 'idoc_parser') and (router['id'], a['id']) in mocks]
        parent = {}
        for step in path:
            steps.append(step)
            item = activities[step]
            if item['type'] != 'call_task':
                continue
            child = tasks[item['config']['taskId']]
            parent[child['id']] = step
            steps.extend((child['id'], a['id']) for a in child['activities'] if a['type'] == 'start')
            if child['name'] in ('Enrichment', 'Transformation'):
                steps.extend((child['id'], a['id']) for a in child['activities']
                             if (child['id'], a['id']) in mocks and a['type'] != 'basic')
        if len(set(steps)) != len(steps):
            decisions.append(f'{router["name"]} reuses a dependency. Check its invocation counts manually.')
            continue
        skipped = [key(row) for row in base['verify'] if row['times'] == 0]
        prefix = base['name'].replace(' · accepted', '')
        healthy = {**base, 'name': (prefix + ' · healthy delivery')[:120],
                   'verifyOrder': [ref(k) for k in steps],
                   'verify': [ref(k, times=1) for k in steps] + [ref(k, times=0) for k in skipped + handlers]}
        yield healthy
        for index, target in enumerate(steps):
            item = activities[target]
            if item['type'] == 'call_task':  # Enter the real child before injecting failure.
                continue
            inputs = base['input'] if target[0] == router['id'] else {'request': base['input']}
            plan = retry_profile(item, project, inputs)
            if plan is None:
                decisions.append(f'{item["name"]} needs a custom retry or recovery expectation in Resilience Lab.')
                continue
            names = sorted(plan.faults) if plan.count and plan.faults else ['ConnectionError']
            if plan.count and plan.faults and 'MinaFault' not in plan.faults:
                for candidate in ('403', '400', 'TimeoutError', 'ConnectionError', 'ValidationError'):
                    fault = simulated_fault(candidate)
                    if plan.faults.isdisjoint({fault['type'], fault['code']}):
                        names.append(candidate)
                        break
            callers = []
            owner = target[0]
            while owner in parent:
                callers.append(parent[owner])
                owner = parent[owner][0]
            faults = [simulated_fault(name) for name in names]
            for node in tasks[target[0]]['activities']:
                cfg = node['config']
                if node['type'] != 'catch' or retry_boolean(cfg.get('catchAll', True)):
                    continue
                if cfg.get('errorCode') and not any(f['code'] == str(cfg['errorCode']) for f in faults):
                    faults.append({**simulated_fault(), 'code': str(cfg['errorCode'])})
                elif cfg.get('errorType') and not any(f['type'] == cfg['errorType'] for f in faults):
                    faults.append(simulated_fault(str(cfg['errorType'])))
            for fault in faults:
                eligible = not plan.faults or not plan.faults.isdisjoint({fault['type'], fault['code'], 'MinaFault'})
                retries = plan.count if eligible else 0
                attempts = [ref(target, attempt=n+1) for n in range(retries+1)]
                checks = [{**attempt, 'on': 'fault', 'path': '/code', 'equals': fault['code']} for attempt in attempts]
                code = fault['type'] if fault['code'] == 'UNAVAILABLE' and fault['type'] != 'ConnectionError' else fault['code']
                label = f'{prefix} · {item["name"]} · {code}'
                other = [row for k, row in mocks.items() if k != target]
                before, after = steps[:index], steps[index+1:]
                if (item['config'].get('errorPolicy') or {}).get('action') in ('ignore', 'continue'):
                    route = after
                    status = 'completed'
                else:
                    result = exception_path(tasks, target, callers, fault)
                    if result is None:
                        decisions.append(f'{item["name"]} has a conditional handler. Verify its outcome manually.')
                        continue
                    route, status = result
                    if status == 'completed' and route[-1][0] != router['id']:
                        route += after[next((i for i,k in enumerate(after) if k[0] != route[-1][0]), len(after)):]
                if set(route).intersection([*before, target]) or len(set(route)) != len(route):
                    decisions.append(f'{item["name"]} revisits a handler. Verify the invocation counts manually.')
                    continue
                absent = [k for k in dict.fromkeys(after + skipped + handlers) if k not in route]
                order = [ref(k) for k in before] + attempts + [ref(k) for k in route]
                if route and status == 'completed' and route[-1][0] == router['id']:
                    last = activities[route[-1]]
                    literal = last['config'].get('inputMappings', {}).get('result')
                    if last['type'] == 'end' and isinstance(literal, str) and literal.startswith('__mina_constant__:'):
                        try:
                            checks.append({'on': 'result', 'path': '', 'equals': json.loads(literal.split(':', 1)[1])})
                        except ValueError:
                            decisions.append('Review the fallback result. Its constant is not valid JSON.')
                yield {'task': base['task'], 'input': base['input'], 'traceInvocations': True,
                       'name': (label + (' · exhausted' if retries else ' · no retry'))[:120],
                       'simulateRetryDelays': True, 'expectedStatus': status,
                       'mocks': other + [ref(target, fault=fault)], 'assertions': checks,
                       'verifyOrder': order if len(order) > 1 else [],
                       'verify': [ref(k, times=1) for k in before + route] + [ref(target, times=len(attempts))]
                                 + [ref(k, times=0) for k in absent]}
                if retries and target in mocks:
                    output = mocks[target]['output']
                    yield {**healthy, 'name': (label + f' · recover on call {len(attempts)}')[:120],
                           'simulateRetryDelays': True,
                           'mocks': other + [ref(target, sequence=[{'fault': fault}] * retries + [{'output': output}])],
                           'assertions': checks[:retries] + [{**attempts[-1], 'on': 'output', 'path': '', 'equals': output}],
                           'verifyOrder': [ref(k) for k in before] + attempts + [ref(k) for k in after],
                           'verify': [row if key(row) != target else ref(target, times=len(attempts))
                                      for row in healthy['verify']]}


def add_resilience_suite(project, baselines, decisions):
    suites = project.get('test_suites', {})
    remaining = 4 * 1024 * 1024 - sum(len(json.dumps(s).encode()) for s in suites.values())
    budget = min(900_000, remaining - 1024)
    cases = []
    for case in resilience_cases(project, baselines, decisions):
        budget -= len(json.dumps(case).encode()) + 2
        if budget < 0 or len(cases) >= 100 or any(len(case[k]) > 1000 for k in ('verify', 'verifyOrder', 'mocks')):
            decisions.append('Resilience Lab reached a suite limit. Review remaining paths separately.')
            break
        cases.append(case)
    if cases:
        suites['AI Resilience Lab'] = {'cases': cases}
        decisions.append(f'AI Resilience Lab includes {len(cases)} checks for nested calls, retry limits and failure paths.')
