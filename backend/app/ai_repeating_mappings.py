"""Compile explicit workbook collections and carry XML choice order between mapped siblings."""
from collections import defaultdict
import re

from .xml_names import XML_ORDER


def collection(field):
    repeats = field['repeats']
    return bool(repeats and repeats[-1] == field['path'])


def compatible(source, target):
    return source['type'] == target['type'] or (source['type'], target['type']) == ('integer', 'number')


def _ref(path):
    return '${last.' + path + '}'


def _children(by_path, base):
    prefix = base + '.'
    return {path[len(prefix):]: field for path, field in by_path.items() if path.startswith(prefix)}


def _same_layout(source, target, source_fields, target_fields):
    if source['type'] != target['type']:
        return False
    incoming = _children(source_fields, source['path'])
    outgoing = _children(target_fields, target['path'])
    if incoming.keys() != outgoing.keys():
        return False
    return all(old['type'] == outgoing[path]['type'] and
               len(old['repeats']) == len(outgoing[path]['repeats']) and
               collection(old) == collection(outgoing[path]) for path, old in incoming.items())


def _relative_name(path):
    return re.sub(r'[-_]', '', path).casefold()


def compile_workbook_mappings(source_fields, target_fields, choices, transforms, collections, calculations, origins):
    selections = dict(choices)
    pipelines = dict(transforms)
    explicit = set(origins)
    nodes = {}
    loop_sources = {}

    def pair(destination, source, location, *, open_collection=False):
        before, after = source_fields[source], target_fields[destination]
        input_loops, output_loops = before['repeats'], after['repeats']
        if len(input_loops) != len(output_loops) or collection(before) != collection(after):
            raise ValueError(f'{location}: {source} and {destination} must have matching repeating levels.')
        if open_collection and not collection(after):
            raise ValueError(f'{location}: select repeating source and target elements for {destination}.')
        for target_loop, source_loop in zip(output_loops, input_loops):
            if target_loop == destination and not open_collection:
                continue
            if target_loop in loop_sources and loop_sources[target_loop] != source_loop:
                raise ValueError(f'{location}: {target_loop} already iterates {loop_sources[target_loop]}; it cannot also iterate {source_loop}.')
            loop_sources[target_loop] = source_loop

    for target, (source, mode, pipeline) in collections.items():
        location = origins[target]
        pair(target, source, location, open_collection=True)
        before, after = source_fields[source], target_fields[target]
        object_items = after['type'] == 'object'
        if (before['type'] == 'object') != object_items:
            raise ValueError(f'{location}: both collections must contain records or both must contain scalar values.')
        descendants = [path for path in explicit if path.startswith(target + '.')]
        same_layout = _same_layout(before, after, source_fields, target_fields) if object_items else compatible(before, after)
        if mode == 'auto':
            mode = 'copy-of' if same_layout and not descendants else 'for-each'
        if mode == 'copy-of':
            if descendants:
                raise ValueError(f'{location}: Copy-Of for {target} conflicts with {origins[min(descendants)]}. Use For Each to map individual child fields.')
            if not same_layout:
                raise ValueError(f'{location}: Copy-Of requires compatible item fields in {source} and {target}. Use For Each and map the child fields.')
        elif object_items:
            if pipeline['functions']:
                raise ValueError(f'{location}: put per-field transformations on child rows of {target}.')
            if not descendants:
                incoming = defaultdict(list)
                for relative, field in _children(source_fields, source).items():
                    if field['type'] != 'object':
                        incoming[_relative_name(relative)].append(field)
                count = 0
                for relative, field in _children(target_fields, target).items():
                    if field['type'] == 'object':
                        continue
                    matches = incoming.get(_relative_name(relative), [])
                    if len(matches) == 1 and compatible(matches[0], field):
                        selections[field['path']] = matches[0]['path']
                        pipelines[field['path']] = {'functions': []}
                        count += 1
                if not count:
                    raise ValueError(f'{location}: no compatible child fields match in {target}. Add workbook rows for the child fields.')
        elif not compatible(before, after) and not pipeline['functions']:
            raise ValueError(f'{location}: {source} and {target} need a compatible scalar conversion.')
        nodes[target] = {'target': target, 'source': _ref(source), 'operator': mode, 'enabled': True,
                         'omitMissing': True, 'targetType': after['type'] + '[]', **pipeline}
        if mode == 'for-each':
            nodes[target]['select'] = _ref(source)

    for target, rule in calculations.items():
        if 'workbookSource' in rule:
            pair(target, rule['workbookSource'], origins[target])

    for target, source in selections.items():
        before, after = source_fields[source], target_fields[target]
        location = origins.get(target) or next((origins[parent] for parent in after['repeats'] if parent in collections), 'Workbook mapping')
        pair(target, source, location)
        pipeline = pipelines[target]
        functions = pipeline['functions']
        if not compatible(before, after) and not functions:
            raise ValueError(f'{location}: {target}: chosen source is incompatible with the target structure/type.')
        if functions and all(function in ('trim', 'upperCase', 'lowerCase') for function in functions) and after['type'] != 'string':
            raise ValueError(f'{location}: Transformation for {target} requires a scalar string field.')
        rule = {'target': target, 'source': _ref(source), 'targetType': after['type'], 'enabled': True,
                'omitMissing': True, **pipeline}
        if collection(after):
            rule['targetType'] += '[]'
            rule['operator'] = 'for-each' if functions else 'copy-of'
            if functions:
                rule['select'] = rule['source']
        nodes[target] = rule

    for target, source in loop_sources.items():
        if target not in nodes:
            nodes[target] = {'target': target, 'source': _ref(source), 'select': _ref(source),
                             'operator': 'for-each', 'enabled': True, 'omitMissing': True}
    return [*nodes.values(), *calculations.values()]


def preserve_choice_order(rules, source_fields, target_fields):
    """Use the same optional child-order binding as Studio's complex drop."""
    target_groups = {path for path, field in target_fields.items()
                     if field.get('xmlGroups') or path + '.' + XML_ORDER in target_fields}
    source_groups = {path for path, field in source_fields.items()
                     if field.get('xmlGroups') or path + '.' + XML_ORDER in source_fields}
    if XML_ORDER in target_fields: target_groups.add('')
    if XML_ORDER in source_fields: source_groups.add('')
    if not target_groups or not source_groups:
        return rules
    aliases = defaultdict(dict)
    conflicts = set()
    seen = {rule['target'] for rule in rules}
    for rule in rules:
        source = rule.get('select') or rule.get('source', '')
        if not isinstance(source, str) or not (match := re.fullmatch(r'\$\{last\.([^}]+)\}', source)):
            continue
        target = rule['target']
        source = match[1]
        while target and source:
            target, _, target_key = target.rpartition('.')
            source, _, source_key = source.rpartition('.')
            if target not in target_groups or source not in source_groups or target_key == XML_ORDER:
                continue
            group = target, source
            previous = aliases[group].setdefault(source_key, target_key)
            if previous != target_key:
                conflicts.add(group)
    by_target = defaultdict(list)
    for (target, source), keys in aliases.items():
        if (target, source) not in conflicts and len(keys) > 1 and len(set(keys.values())) == len(keys):
            by_target[target].append((source, keys))
    orders = []
    for target, options in by_target.items():
        path = (target + '.' if target else '') + XML_ORDER
        if len(options) == 1 and path not in seen:
            source, keys = options[0]
            orders.append({'target': path, 'source': _ref((source + '.' if source else '') + XML_ORDER),
                           'targetType': 'string[]', 'enabled': True, 'omitMissing': True,
                           'autoGenerated': True, 'xmlOrderAliases': keys})
    return [*rules, *orders]
