"""Derive AI Build task interfaces from the actual call bindings."""
from copy import deepcopy
import re

from .ai_build_assets import _check_rule_fields, task_object_contract
from .ai_build_stages import _ref


def _field(schema, path, *, strict=False, owner=''):
    node = schema
    for part in path.split('.') if path else ():
        if node.get('type') == 'array' and part.isdecimal():
            node = node.get('items', {})
        elif part in node.get('properties', {}):
            node = node['properties'][part]
        elif strict and not node.get('unobserved') and node.get('type') != 'any':
            raise ValueError(f'{owner} response does not contain {path}. Check the response example and binding.')
        else:
            return {}
    return deepcopy(node)


def _add(schema, path, value):
    node = schema
    for part in path.split('.'):
        if part.isdecimal():
            node.setdefault('type', 'array')
            node = node.setdefault('items', {})
        else:
            node.setdefault('type', 'object')
            node = node.setdefault('properties', {}).setdefault(part, {})
    if not node:
        node.update(deepcopy(value))


def _interface(task, schema):
    task['input_schema'] = schema
    start = task['activities'][0]['config']
    start.pop('outputSchemaId', None)
    start.update(outputSchema=deepcopy(schema), mapRootDirectly=True,
                 inputMappings={key:'${input.'+key+'}' for key in schema.get('properties', {})})


def _empty_safe(bindings):
    # An unmapped Call passes the preceding activity output at runtime.
    return bindings or {'payload':'__mina_constant__:{}'}


def _project_enrichment(tasks, source, plan):
    """Project only the fields needed by named calls, preserving full-body consumers."""
    from .ai_build_stages import _replace
    task = tasks['Enrichment']
    if not source.get('properties') or plan.get('branch'):
        return
    calls = [a['config']['inputMappings'] for a in task['activities'] if a['type']=='call_task']
    selected = {}
    for bindings in calls:
        for expression in bindings.values():
            if expression == '${input.request}':
                return
            if isinstance(expression, str) and expression.startswith('${input.request.'):
                path = expression[len('${input.request.'):-1]
                if any(part.isdecimal() for part in path.split('.')):
                    return
                selected[path] = expression
    if not selected:
        return
    # A whole-object binding subsumes references to individual descendants.
    roots = [p for p in selected if not any(p.startswith(k+'.') for k in selected if k != p)]
    schema = task_object_contract({})
    for path in roots:
        _add(schema, path, _field(source, path))
    inbound = next(a for a in tasks['Main']['activities'] if a['config'].get('taskId') == task['id'])
    inbound['config']['inputMappings'] = {key:selected[key] for key in roots}
    for bindings in calls:
        bindings.update(_replace(bindings, 'input.request', 'input'))
    _interface(task, schema)
    task['activities'][-1]['config']['inputMappings']['value'] = _ref(task['activities'][0]['id'])
    task['output_schema']['properties']['value'] = deepcopy(schema)
    plan['fixes'].append('Projected Enrichment input from ' + ', '.join(roots) + '.')


def wire_steps(plan, tasks, named_step):
    parent = tasks['Enrichment']
    source_schema = parent['activities'][0]['config'].get('outputSchema', {})
    waves = plan['waves']
    owners = {child:wave for wave, branches in waves.items() for child in branches}
    calls = {step['config']['taskId']:step['config'] for task in [parent, *(tasks[w] for w in waves)]
             for step in task['activities'] if step['type']=='call_task'}
    slots = plan.get('slots', {})
    declared = {named_step(plan, name):schema for name,schema in plan.get('responses',{}).items()}
    results = {}
    for name, action in plan['steps'].items():
        schema = deepcopy(declared.get(name, {}))
        if action and action[0]=='SELECT' and not schema:
            schema = task_object_contract({'rows':{'type':'array','items':{}},'rowCount':{'type':'integer'}})
        for source,path,_,_ in slots.values():
            if source == name and path:
                if name in declared:
                    _field(schema, path, strict=True, owner=name)
                else:
                    _add(schema, path, {})
        results[name] = schema
        tasks[name]['output_schema'] = schema

    # Build leaf interfaces first. Each parallel wave receives the union of
    # branch inputs, but each branch receives only its own parameters.
    wave_args = {wave:{} for wave in waves}
    wave_shapes = {wave:task_object_contract({}) for wave in waves}
    for name, action in plan['steps'].items():
        if not action:
            continue
        child = tasks[name]
        wave = owners.get(name)
        outer = calls[tasks[wave or name]['id']]['inputMappings']
        step = next(a for a in child['activities'] if a['type'] in ('http','jdbc'))
        fields = step['config']['inputMappings']
        args, schema = {}, task_object_contract({})
        for key, expr in list(fields.items()):
            if not isinstance(expr,str):
                continue
            match = re.fullmatch(r'\$\{input\.([\w.-]+)\}', expr)
            if not match:
                continue
            path = match[1]
            if path in slots:
                source, result_path, target, field = slots[path]
                if target != name:
                    raise ValueError(f'Invalid result binding for {name}.')
                wire = outer[path]
                shape = _field(results[source],result_path)
                if key != 'body' and shape.get('type') in ('object','array'):
                    raise ValueError(f'{name}.{field} needs a scalar. Select a field inside {source}.{result_path}.')
                label = field
                if key=='body' or field.startswith('minaPath'):
                    label = result_path.split('.')[-1] if result_path else source
                if label.isdecimal() or label in ('request','payload','original','transactionId'):
                    label = source+'Result'
                shape.setdefault('description', 'From '+source+('.'+result_path if result_path else ''))
            elif path=='request' or path.startswith('request.'):
                wire = _check_rule_fields(expr, source_schema, name, infer=True, structures=True)
                field_path = wire[len('${input.request.'):-1] if path!='request' else ''
                shape = _field(source_schema, field_path)
                if key != 'body' and shape.get('type') in ('object','array'):
                    raise ValueError(f'{name}.{key} needs a scalar. Select a field inside {field_path}.')
                label = path
                if field_path and (source_schema.get('properties') or step['type']=='http'):
                    label = field_path.split('.')[-1]
                    if label in ('payload','request','transactionId','original') or label.isdecimal():
                        label = 'sourceValue'
            else:
                continue
            base = label
            index = 2
            while label in args and args[label] != wire:
                label = base + str(index)
                index += 1
            if wave:
                shared = name+'_'+label.replace('.','_')
                while shared in wave_args[wave] and wave_args[wave][shared] != wire:
                    shared += '_'
                wave_args[wave][shared] = wire
                _add(wave_shapes[wave], shared, shape)
                wire = '${input.' + shared + '}'
            args[label] = wire
            _add(schema, label, shape)
            fields[key] = '${input.'+label+'}'
            if path in slots:
                plan['contractChecks'].append((source, result_path, name, label))
        calls[child['id']]['inputMappings'] = _empty_safe(args)
        _interface(child, schema)
        plan['fixes'].append(f'{name} receives '+(', '.join(args) or 'no request fields')+'.')

    for wave,names in waves.items():
        task = tasks[wave]
        calls[task['id']]['inputMappings'] = _empty_safe(wave_args[wave])
        _interface(task, wave_shapes[wave])
        task['output_schema'] = task_object_contract({name:results[name] for name in names})
    _project_enrichment(tasks, source_schema, plan)
    data = task_object_contract(results)
    parent['output_schema']['properties']['data'] = data
    for name in ('Transformation','Publication'):
        tasks[name]['input_schema']['properties']['enrichment'] = deepcopy(data)


def contract_tests(project, plan):
    """Exercise the real mappings with synthetic results instead of copying sample values."""
    from .mapper import get_path

    def example(schema, seed):
        kind = schema.get('type')
        if kind == 'object':
            return {k:example(v, seed+'-'+k) for k,v in schema.get('properties', {}).items()}
        if kind == 'array':
            return [example(schema.get('items', {}), seed+'-1')]
        if kind in ('integer','number'):
            return 7
        if kind == 'boolean':
            return False
        return seed

    tasks = {t['name']:t for t in project['tasks']}
    stage = tasks['Enrichment']
    outputs, mocks, checks = {}, [], []
    for name in plan['steps']:
        task = tasks[name]
        step = next((a for a in task['activities'] if a['type'] in ('http','jdbc')), None)
        if step:
            outputs[name] = example(task['output_schema'], 'fixture-'+name)
            mocks.append(dict(task=task['id'], activity=step['id'], output=outputs[name]))
    for source, path, target, field in plan['contractChecks']:
        if plan.get('branch') and target in plan['branch'][1:]:
            continue
        value = get_path(outputs[source], path)
        if value is not None:
            checks.append(dict(task=tasks[target]['id'], activity='Start', on='output',
                               path='/'+field, equals=value))
    if checks:
        case = dict(name='Verify intermediate task inputs', task=stage['id'],
                    input=example(stage['input_schema'], 'sample'), mocks=mocks, assertions=checks)
        project.setdefault('test_suites', {})['AI Intermediate contracts'] = {'cases':[case]}


def infer_custom_inputs(proposal):
    """Fill undeclared custom task contracts from statically known caller mappings."""
    from graphlib import CycleError, TopologicalSorter

    tasks = {t['id']:t for t in proposal['project']['tasks']}
    incoming = {key:[] for key in tasks}
    for task in tasks.values():
        for step in task['activities']:
            if step['type']=='call_task' and step['config'].get('taskId') in tasks:
                incoming[step['config']['taskId']].append((task,step))

    def read(parent, call, expr):
        ref = re.fullmatch(r'\$\{([\w.-]+)\}', expr) if isinstance(expr,str) else None
        if not ref:
            return {}
        root, _, path = ref[1].partition('.')
        if root == 'input':
            return _field(parent.get('input_schema') or {},path)
        if root == 'last':
            sources = [edge['source'] for edge in parent['transitions'] if edge['target']==call['id']]
            if len(sources)!=1:
                return {}
            root = sources[0]
        elif root == 'activities':
            root, _, path = path.partition('.')
            path = path.removeprefix('output.') if path != 'output' else ''
        step = next((a for a in parent['activities'] if a['id']==root),None)
        if not step:
            return {}
        cfg = step['config']
        shape = cfg.get('outputSchema') or cfg.get('targetSchema')
        if step['type']=='call_task':
            shape = tasks.get(cfg.get('taskId'),{}).get('output_schema')
        elif step['type']=='start' and not shape:
            shape = parent.get('input_schema')
        return _field(shape,path) if isinstance(shape,dict) else {}

    graph = {key:{parent['id'] for parent,_ in calls} for key,calls in incoming.items()}
    # Recursive calls (a retry task calling itself) have no caller-first order.
    # Infer only tasks whose callers are all resolved; leave cyclic ones as declared.
    sorter = TopologicalSorter(graph)
    try:
        sorter.prepare()
    except CycleError:
        pass  # get_ready() still yields every task outside the cycle.
    order = []
    while ready := sorter.get_ready():
        order.extend(ready)
        sorter.done(*ready)
    for key in order:
        task = tasks[key]
        if not incoming[key] or task.get('input_schema'):
            continue
        start = next((a for a in task['activities'] if a['type']=='start'),None)
        if not start or any(start['config'].get(k) for k in ('outputSchema','inputMappings','interfaceSchemaId','interfaceSchemaText')):
            continue
        candidates = []
        for parent,call in incoming[key]:
            args = call['config'].get('inputMappings') or {}
            if set(args) <= {'payload'}:
                shape = read(parent,call,args.get('payload','${last}'))
            else:
                shape = task_object_contract({})
                for name,expr in args.items():
                    if re.fullmatch(r'[\w-]+(?:\.[\w-]+)*',name):
                        _add(shape,name,read(parent,call,expr))
            candidates.append(shape)
        if any(candidate!=candidates[0] for candidate in candidates):
            proposal.setdefault('assetFindings',[]).append(f"{task['name']} receives different input structures. Review its callers.")
        elif candidates[0].get('properties'):
            # Keep pass-through Start semantics so additional runtime fields survive.
            task['input_schema'] = candidates[0]
            proposal.setdefault('planningDecisions',[]).append(f"Inferred {task['name']} inputs from its caller mappings.")

