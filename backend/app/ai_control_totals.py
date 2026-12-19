"""Compile batch reconciliation instructions into a Validation activity."""
from copy import deepcopy
import json
import re

from .control_totals import number
from .mapper import get_path, set_path
from .mapper_assistant import fields
from .models import AIBuildSample


_PREFIX = r'(?:check|validate|verify|ensure|reconcile)\s+(?:that\s+)?(?:the\s+)?(?:record\s+)?'
_AUTO = _PREFIX + r'(?:batch|control) totals?\b'
_RULE = re.compile(_PREFIX + r'(sum|count|number)\s+of\s+([\w.-]+?)\s+'
                   r'(?:matches|equals|against|is equal to|=)\s+([\w.-]+?)'
                   r'(?:\s+within\s+(\d+(?:\.\d+)?))?\.?', re.I)


def extract(prompt):
    rules, remaining = {}, []
    fenced = False
    for line in prompt.splitlines():
        if line.lstrip().startswith('```'):
            fenced = not fenced
        if fenced or not re.search(_PREFIX + r'(sum|count|number)\s+of\b|' + _AUTO, line, re.I):
            remaining.append(line)
            continue
        for sentence in re.split(r'(?<=[.!?])\s+', line):
            text = sentence.strip()
            if re.fullmatch(_AUTO + r'\.?', text, re.I):
                rules['auto'] = True
                continue
            match = _RULE.fullmatch(text)
            if not match:
                if re.match(_PREFIX + r'(sum|count|number)\s+of\b', text, re.I):
                    raise ValueError('Use “Check the count of lines against lineCount” or “Validate the sum of lines.amount matches total within 0.01”.')
                remaining.append(sentence)
                continue
            key = 'sum' if match[1].lower() == 'sum' else 'count'
            if key in rules or (key == 'count' and match[4]):
                raise ValueError('Use one count and one sum per collection. Only a sum supports tolerance.')
            rules[key] = (match[2], match[3], match[4])
    return ('\n'.join(remaining) if rules else prompt), rules


def bind(rules, shape):
    leaves = fields(shape) if shape else []
    if rules.get('auto'):
        if len(rules) > 1:
            raise ValueError('Choose automatic reconciliation or explicit count and sum rules.')
        rules = infer_controls(leaves)

    def resolve(path, options):
        if not shape or path in options:
            return path
        def key(name):
            return re.sub('[_-]', '', name.casefold())
        matches = [name for name in options if key(name) == key(path) or key(name).endswith('.' + key(path))]
        if len(matches) != 1:
            raise ValueError(f'Control totals field {path} is missing or ambiguous. Provide a qualified source path.')
        return matches[0]

    config = {'operation':'control_totals', 'onMismatch':'Report'}
    paths = {}
    repeated = {item['path']:item['repeats'][0] for item in leaves if len(item['repeats']) == 1}
    for kind, (path, expected, tolerance) in rules.items():
        if not all(re.fullmatch(r'[\w-]+(?:\.[\w-]+)*', p) for p in (path, expected)):
            raise ValueError('Use dotted field names for control totals.')
        if kind == 'sum':
            path = resolve(path, repeated)
            collection = repeated.get(path, path.rpartition('.')[0])
            if not collection:
                raise ValueError('Provide the repeating field and amount path, for example lines.amount.')
            config.update(amountPath=path[len(collection)+1:], tolerance=tolerance or '0')
            number(config['tolerance'], 'Tolerance')
        else:
            collection = resolve(path, set(repeated.values()))
        if paths.setdefault('records', collection) != collection:
            raise ValueError('The count and sum must refer to the same repeating collection.')
        paths['expectedTotal' if kind == 'sum' else 'expectedCount'] = resolve(
            expected, {item['path'] for item in leaves if not item['repeats']})
    if len(set(paths.values())) != len(paths) or any(a.startswith(b+'.') for a in paths.values() for b in paths.values()):
        raise ValueError('Use separate header fields for totals and the repeating records.')
    config['inputMappings'] = {key:'${input.request.' + path + '}' for key, path in paths.items()}
    return config, paths


def infer_controls(leaves):
    """Prefer a diagnostic over guessing between amounts, currencies or collections."""
    def pick(names, repeating=False):
        matches = [item for item in leaves if len(item['repeats']) == int(repeating)
                   and re.sub('[_-]', '', item['path'].rsplit('.', 1)[-1].casefold()) in names
                   and item['type'] in ('integer', 'number', 'string')]
        if len(matches) > 1:
            raise ValueError('Ambiguous control totals fields. Specify the paths explicitly: ' +
                             ', '.join(item['path'] for item in matches[:5]))
        return matches[0] if matches else None

    count = pick({'count','recordcount','linecount','itemcount','totalrecords','expectedcount'})
    total = pick({'total','totalamount','grandtotal','controltotal','batchtotal','expectedtotal'})
    rules = {}
    if total:
        amount = pick({'amount','netamount','lineamount','linetotal','extendedamount'}, True)
        if not amount:
            raise ValueError('Specify the amount field, for example Check the sum of lines.net against total.')
        rules['sum'] = (amount['path'], total['path'], None)
    if count:
        collections = {item['repeats'][0] for item in leaves if len(item['repeats']) == 1}
        if len(collections) != 1:
            raise ValueError('Specify the collection, for example Check the count of lines against lineCount.')
        rules['count'] = (collections.pop(), count['path'], None)
    if not rules:
        raise ValueError('Attach a source with a declared count or total, or specify explicit reconciliation paths.')
    return rules


def fixtures(plan, samples):
    """Generate one balanced example and a separate mismatch per control."""
    config, paths = plan
    fixture = next((json.loads(row.content) for row in samples if row.expected_outcome == 'accepted'), {'request':{}})
    request = fixture['request']
    rows = get_path(request, paths['records'])
    if not isinstance(rows, list) or not rows:
        rows = [{}, {}]
        set_path(request, paths['records'], rows, owned=True)
    if 'expectedCount' in paths:
        set_path(request, paths['expectedCount'], len(rows))
    if 'expectedTotal' in paths:
        for i, row in enumerate(rows):
            if config['amountPath']:
                if not isinstance(row, dict):
                    rows[i] = row = {}
                set_path(row, config['amountPath'], i+1)
            else:
                rows[i] = i+1
        set_path(request, paths['expectedTotal'], sum(range(1, len(rows)+1)))
    yield AIBuildSample(name='Balanced batch', content=json.dumps(fixture), expected_outcome='accepted')
    for key in ('expectedCount', 'expectedTotal'):
        if key not in paths:
            continue
        bad = deepcopy(fixture)
        set_path(bad['request'], paths[key], 0 if key == 'expectedCount' else -int(config['tolerance'].split('.')[0])-1)
        label = 'count' if key == 'expectedCount' else 'total'
        yield AIBuildSample(name='Mismatched '+label, content=json.dumps(bad), expected_outcome='validation-failed')
    yield from (row for row in samples if row.expected_outcome != 'accepted')

