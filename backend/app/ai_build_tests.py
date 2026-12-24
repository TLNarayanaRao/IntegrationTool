"""Compile isolated routing checks from the final AI Build call graph."""
import json
from copy import deepcopy

from .ai_activity_catalog import SOURCE_OUTPUTS
from .mypyunit import Probes
from .retry_policy import outbound_activity
from .ai_rule_inference import generate_policy_samples
from .ai_resilience import add_resilience_suite, exception_path, retry_profile, simulated_fault


def mock_response(item, request, enrichment):
    kind, config = item['type'], item['config']
    operation = config.get('operation')
    if operation in ('parse', 'idoc_parser'):
        if config.get('includeStructuredDocument'):
            return {'structuredDocument': request}
        return {'value': request} if kind == 'avro' else request
    field = SOURCE_OUTPUTS.get((kind, operation))
    if field == 'messages.0.data':
        return {'messages': [{'data': request}]}
    if field:
        return {field: request}
    if operation == 'render':
        return {'content': 'sample', 'avroBytes': 'AA=='}
    if kind in ('mapper', 'transform', 'ai_transform'):
        return {'document': request}
    return enrichment if enrichment is not None else {'accepted': True}


def with_collection(value, path, items):
    result = deepcopy(value)
    node = result
    for part in path[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[path[-1]] = items
    return result


def routing_cases(project, examples, baselines=None):
    tasks = {task['id']: task for task in project['tasks']}
    for router in tasks.values():
        if not (router['name'] == 'Router' or router['name'].startswith('Router-')):
            continue
        main_call = next((a for a in router['activities'] if a['type'] == 'call_task'
                          and a['id'].startswith('Call-Main')), None)
        if not main_call:
            continue
        main = tasks[main_call['config']['taskId']]
        stages = [a for a in main['activities'] if a['type'] == 'call_task']
        if len(stages) != 5:
            continue
        reachable = {}
        pending = [router]
        while pending:
            task = pending.pop()
            if task['id'] in reachable:
                continue
            reachable[task['id']] = task
            for item in task['activities']:
                child = item['config'].get('taskId')
                if item['type'] == 'call_task' and child in tasks:
                    pending.append(tasks[child])
        publication = tasks[stages[-1]['config']['taskId']]
        group = next((g['config'] for g in publication['groups'] if g['id'] == 'Deliver-Items'), None)
        for outcome, fixture in examples:
            request = fixture['request']
            mapped = None
            if group and outcome == 'accepted':
                path = group['source'][len('${input.value.'):-1].split('.')
                transform = tasks[stages[-2]['config']['taskId']]
                if 'value.document' in transform['activities'][-1]['config'].get('inputMappings', {}):
                    # Transformation-End adds the envelope around the mapper result.
                    mapped = with_collection({}, path, [{'id': 1}])
                else:
                    request = with_collection(request, path, [{'id': 1}])
            mocks = []
            for task in reachable.values():
                for item in task['activities']:
                    kind, cfg = item['type'], item['config']
                    if kind in ('mapper', 'transform', 'ai_transform') or not Probes.isolated_activity(kind, cfg):
                        data = fixture.get('enrichment') if task['name'] == 'Enrichment' else None
                        mocks.append({'task': task['id'], 'activity': item['id'],
                                      'output': mapped if mapped and kind == 'mapper' else mock_response(item, request, data)})
            order = [{'task': router['id'], 'activity': main_call['id']}]
            verify = []
            if outcome == 'accepted':
                order.extend({'task': main['id'], 'activity': step['id']} for step in stages)
                verify.append({**order[-1], 'times': 1})
            else:
                order.append({'task': main['id'], 'activity': stages[0]['id']})
                verify.append({'task': main['id'], 'activity': stages[-1]['id'], 'times': 0})
            destinations = [item for item in publication['activities']
                            if outbound_activity(item['type'], item['config'].get('operation', ''))]
            selected = fixture.get('branch')
            for index, item in enumerate(destinations):
                target = {'task': publication['id'], 'activity': item['id']}
                invoked = outcome == 'accepted' and selected in (None, index)
                verify.append({**target, 'times': int(invoked)})
                if invoked:
                    order.append(target)
            for item in router['activities']:
                if item['type'] == 'confirm' or item['config'].get('operation') in ('sqs_ack', 'cdc_ack'):
                    order.append({'task': router['id'], 'activity': item['id']})
            case = {'name': f'{router["name"]} · {outcome}', 'task': router['id'], 'traceInvocations': True,
                    'input': request if isinstance(request, dict) else {'value': request},
                    'mocks': mocks, 'verifyOrder': order, 'verify': verify}
            if fixture.get('checkName','').startswith('Mismatched '):
                case['name'] += ' · ' + fixture['checkName']
            if selected is not None:
                case['name'] += ' · ' + ('match' if selected == 0 else 'otherwise' if selected == len(destinations) - 1 else f'match {selected + 1}')
            if outcome != 'accepted':
                case['assertions'] = [{'task': router['id'], 'activity': main_call['id'],
                                       'on': 'output', 'path': '/status', 'equals': outcome}]
            if baselines is not None:
                baselines.append((outcome, case))
            yield case
            if outcome == 'accepted':
                for index, item in enumerate(destinations):
                    if selected not in (None, index):
                        continue
                    plan = retry_profile(item, project)
                    if not plan or not plan.count:
                        continue
                    target = {'task': publication['id'], 'activity': item['id']}
                    original = next((row for row in mocks if row['task'] == target['task'] and row['activity'] == item['id']), None)
                    if original is None:
                        continue
                    fault = simulated_fault(min(plan.faults, default='ConnectionError'))
                    recovery = {**target, 'sequence': [{'fault': fault}, {'output': original['output']}]}
                    yield {**case, 'name': f'{router["name"]} · recover {item["name"]}'[:120],
                           'simulateRetryDelays': True, 'mocks': [recovery if row is original else row for row in mocks],
                           'verify': [{**row, 'times': 2} if row['task'] == target['task'] and row['activity'] == target['activity']
                                      else row for row in verify],
                           'assertions': [{**target, 'on': 'fault', 'path': '/code', 'equals': fault['code']},
                                          {**target, 'on': 'output', 'attempt': 2, 'path': '', 'exists': True}]}


def boundary_cases(project):
    for task in project['tasks']:
        for group in task['groups']:
            if group['id'] != 'Deliver-Items':
                continue
            cfg = group['config']
            path = cfg['source'][len('${input.'):-1].split('.')
            size = cfg['batchSize']
            targets = [{'task': task['id'], 'activity': key} for key in group['member_activity_ids']]
            end = {'task': task['id'], 'activity': task['activities'][-1]['id']}
            mocks = [{**target, 'output': {'sent': True}} for target in targets]
            for count in sorted({0, 1, size, size + 1}):
                batches = (count + size - 1) // size
                yield {'name': f'Deliver {count} records', 'task': task['id'],
                       'input': with_collection({}, path, list(range(count))), 'mocks': mocks,
                       'verify': [{**t, 'times': batches} for t in targets] + [{**end, 'times': 1}],
                       **({'verifyOrder': [{**t, 'attempt': n+1} for n in range(batches) for t in targets]
                                          + [end]} if batches else {})}
            for title, value in [('Missing collection', {'value': {}}),
                                 ('Object instead of array', with_collection({}, path, {'id': 1}))]:
                yield {'name': title, 'task': task['id'], 'input': value,
                       'expectedStatus': 'failed', 'mocks': mocks,
                       'verify': [{**t, 'times': 0} for t in targets]}
            for index, target in enumerate(targets):
                sender = next(a for a in task['activities'] if a['id'] == target['activity'])
                if (sender['config'].get('advanced') or {}).get('retryEnabled'):
                    continue
                fail = {**target, 'sequence': [
                    {'output': {'sent': True}}, {'fault': {'message': 'Second send failed', 'code': 'UNAVAILABLE'}}]}
                title = 'Stop after second send fails' if len(targets) == 1 else f'Stop on batch 2 at destination {index+1}'
                yield {'name': title, 'task': task['id'],
                       'input': with_collection({}, path, list(range(2 * size + 1))),
                       'expectedStatus': 'failed', 'mocks': [*mocks[:index], fail, *mocks[index+1:]],
                       'assertions': [{**target, 'on': 'fault', 'attempt': 2, 'path': '/code', 'equals': 'UNAVAILABLE'}],
                       'verify': [{**t, 'times': 2 if i <= index else 1} for i, t in enumerate(targets)]
                                 + [{**end, 'times': 0}]}


def failure_cases(project, cases):
    tasks = {t['id']: t for t in project['tasks']}
    seen = set()
    for case in cases:
        router = tasks[case['task']]
        if ' · accepted' not in case['name'] or not any(a['id'] == 'Catch-Router-Fault' for a in router['activities']):
            continue
        for mock in case['mocks']:
            task = tasks[mock['task']]
            target = {key: mock[key] for key in ('task', 'activity')}
            item = next(a for a in task['activities'] if a['id'] == mock['activity'])
            key = (router['id'], task['id'], item['id'])
            if key in seen or not (item['type'] == 'mapper' or item['config'].get('operation') == 'parse'
                                   or target in case['verifyOrder'] and task['name'] == 'Publication'):
                continue
            seen.add(key)
            plan = retry_profile(item, project)
            if not plan or (item['config'].get('errorPolicy') or {}).get('action') in ('continue', 'ignore'):
                continue
            attempts = 1 + plan.count
            failure = {**target, 'fault': simulated_fault(min(plan.faults, default='ConnectionError'))}
            checks = [{**target, 'times': attempts}]
            for a in router['activities']:
                if a['id'] in ('Catch-Router-Fault', 'Rethrow-Router-Fault'):
                    checks.append({'task': router['id'], 'activity': a['id'], 'times': 1})
                if a['type'] == 'confirm' or a['config'].get('operation') in ('sqs_ack', 'cdc_ack'):
                    checks.append({'task': router['id'], 'activity': a['id'], 'times': 0})
            prior = case['verifyOrder'][:case['verifyOrder'].index(target)] if target in case['verifyOrder'] else []
            checks.extend({**v, 'times': int({'task': v['task'], 'activity': v['activity']} in prior)} for v in case['verify']
                          if tasks[v['task']]['name'] == 'Publication' and (v['task'], v['activity']) != key[1:])
            yield {'name': f'{router["name"]} · fail {item["id"]}'[:120], 'task': router['id'],
                   'input': case['input'], 'traceInvocations': True, 'expectedStatus': 'failed', 'simulateRetryDelays': True,
                   'mocks': [failure if m is mock else m for m in case['mocks']], 'verify': checks,
                   'assertions': [{**target, 'on': 'fault', 'path': '/code', 'equals': failure['fault']['code']}]}


def retry_cases(project, cases):
    """Exercise each selected fault at the final retry and an excluded fault at attempt one."""
    tasks = {task['id']: task for task in project['tasks']}
    for case in cases:
        if ' · accepted' not in case['name']:
            continue
        for target in case['verifyOrder']:
            task = tasks[target['task']]
            if task['name'] != 'Publication':
                continue
            item = next(a for a in task['activities'] if a['id'] == target['activity'])
            plan = retry_profile(item, project)
            original = next((m for m in case['mocks'] if all(m[k] == v for k, v in target.items())), None)
            if not plan or not plan.count or not original:
                continue
            def replace_mock(behavior):
                return [{**target, **behavior} if m is original else m for m in case['mocks']]
            def counts(times):
                return [{**v, 'times': times} if all(v[k] == val for k, val in target.items()) else v
                        for v in case['verify']]
            attempts = [{**target, 'attempt': i + 1} for i in range(plan.count + 1)]
            for name in sorted(plan.faults or {'ConnectionError'}):
                fault = simulated_fault(name)
                order = [entry for step in case['verifyOrder'] for entry in (attempts if step == target else [step])]
                yield {**case, 'name': f'{name} · recover on call {len(attempts)} · {item["name"]}'[:120],
                       'simulateRetryDelays': True, 'verify': counts(len(attempts)), 'verifyOrder': order,
                       'mocks': replace_mock({'sequence': [{'fault': fault}] * plan.count + [{'output': original['output']}]}),
                       'assertions': [{**a, 'on': 'fault', 'path': '/code', 'equals': fault['code']} for a in attempts[:-1]]
                                     + [{**attempts[-1], 'on': 'output', 'path': '', 'equals': original['output']}]}
            if not plan.faults or 'MinaFault' in plan.faults:
                continue
            fault = next((f for f in map(simulated_fault, ['403', '400', 'TimeoutError', 'ConnectionError', 'ValidationError'])
                          if not plan.faults.intersection({f['code'], f['type']})), None)
            if fault:
                calls = []
                owner = task['id']
                for step in reversed(case['verifyOrder']):
                    activity = next(a for a in tasks[step['task']]['activities'] if a['id'] == step['activity'])
                    if activity['type'] == 'call_task' and activity['config']['taskId'] == owner:
                        owner = step['task']
                        calls.append((owner, step['activity']))
                route = exception_path(tasks, (target['task'], target['activity']), calls, fault)
                if not route or route[1] != 'failed':
                    continue
                checks = [{**target, 'times': 1}]
                for a in tasks[case['task']]['activities']:
                    if a['type'] == 'confirm' or a['config'].get('operation') in ('sqs_ack', 'cdc_ack'):
                        checks.append({'task': case['task'], 'activity': a['id'], 'times': 0})
                yield {'name': f'{fault["code"]} · no retry · {item["name"]}'[:120], 'task': case['task'],
                       'input': case['input'], 'traceInvocations': True, 'expectedStatus': 'failed',
                       'simulateRetryDelays': True, 'mocks': replace_mock({'fault': fault}), 'verify': checks,
                       'assertions': [{**target, 'on': 'fault', 'path': '/code', 'equals': fault['code']}]}


def add_routing_suite(proposal, stage_rules=None, route_conditions=None):
    tests = proposal.get('generatedRuleTests', [])
    examples = [(test['expectedOutcome'], {**json.loads(test['fixture']), 'checkName':test['name']})
                for test in tests if test['status'] == 'passed']
    if not proposal.get('inferredRules') and not tests and not proposal.get('ruleCoverageGaps'):
        examples = [('accepted', {'request': {'orderId': 'DEMO-101', 'amount': 25, 'status': 'NEW'}})]
    if route_conditions:
        examples = [row for row in examples if row[0] != 'accepted']
        # Each branch needs an input that meets its condition; the last one meets none of them.
        branches = [[f'not ({condition})'] for condition in route_conditions] + [list(route_conditions)]
        for branch, rejections in enumerate(branches):
            gates = {**(stage_rules or {})}
            gates['Filters'] = [*gates.get('Filters', []), *((rejection, 'Route selection') for rejection in rejections)]
            samples, _ = generate_policy_samples(gates)
            accepted = next((sample for sample in samples if sample.expected_outcome == 'accepted'), None)
            if accepted:
                examples.append(('accepted', {**json.loads(accepted.content), 'branch': branch}))
            else:
                proposal['planningDecisions'].append(f'No accepted input found for publication branch {branch + 1}. Review this route manually.')
    project = proposal['project']
    cases = []
    size = 0
    baselines = []
    for case in routing_cases(project, examples, baselines):
        size += len(json.dumps(case).encode())
        if len(cases) >= 100 or size > 900_000 or len(case['mocks']) > 1000:
            proposal['planningDecisions'].append('Additional routing tests exceeded the suite limits. Split the design to cover remaining paths.')
            break
        cases.append(case)
    if cases:
        project['test_suites'] = {'AI Router checks': {'cases': cases}}
        proposal['planningDecisions'].append(
            f'Created {len(cases)} MYPYUnit routing checks. External calls, parsers and transformations use synthetic mocks.')
    else:
        proposal['planningDecisions'].append('No automatic routing fixture was available. Add a representative input in MYPYUnit.')
    for name, generated in [('AI Delivery checks', boundary_cases(project)), ('AI Failure checks', failure_cases(project, cases)),
                            ('AI Retry checks', retry_cases(project, cases))]:
        rows, size = [], 0
        for row in generated:
            size += len(json.dumps(row).encode())
            if len(rows) >= 100 or size > 900_000:
                proposal['planningDecisions'].append(f'{name} reached the suite limit. Review remaining cases.')
                break
            rows.append(row)
        if rows:
            project.setdefault('test_suites', {})[name] = {'cases': rows}
            proposal['planningDecisions'].append(f'{name} includes {len(rows)} isolated MYPYUnit cases.')
    if cases:
        add_resilience_suite(project, baselines, proposal['planningDecisions'])
