"""Build reviewable JSON contracts and a local comparison fixture from mapping rows."""
from datetime import datetime, time
import json
import math
import re

from .json_exact import dumps_exact, exact_float

TYPES = {
    'str': 'string', 'string': 'string', 'text': 'string', 'date': 'string', 'datetime': 'string',
    'int': 'integer', 'integer': 'integer', 'long': 'integer', 'short': 'integer',
    'decimal': 'number', 'number': 'number', 'float': 'number', 'double': 'number',
    'boolean': 'boolean', 'bool': 'boolean',
}


def scalar(kind, value, declared=None):
    if value is None:
        return None
    if kind == 'string':
        if declared == 'date' and isinstance(value, datetime) and value.time() == time() and value.tzinfo is None:
            # Excel stores dates as midnight datetimes. A date column means YYYY-MM-DD.
            return value.date().isoformat()
        return value.isoformat() if hasattr(value, 'isoformat') else str(value)
    if kind == 'boolean':
        if str(value).lower() in ('true', 'false', '1', '0'):
            return str(value).lower() in ('true', '1')
    elif not isinstance(value, bool):
        if kind == 'integer' and re.fullmatch(r'[+-]?\d+', str(value)):
            return int(value)
        if kind == 'number':
            try:
                number = float(value)
                if math.isfinite(number):
                    # Text such as 12345678901234567.89 keeps every digit.
                    return exact_float(value.strip(), number) if isinstance(value, str) else number
            except (TypeError, ValueError, OverflowError):
                pass
    raise ValueError(f'Expected a {kind} sample.')


class WorkbookContracts:
    def __init__(self):
        self.schemas = {role: {'type': 'object', 'properties': {}} for role in ('source', 'target')}
        self.examples = {'source': {}, 'target': {}}
        self.fields = {}
        self.notes = []
        self.defaults = set()
        self.rows = 0

    def add(self, sheet, index, headers, row, source, target, rule):
        self.rows += 1
        if self.rows > 5000:
            raise ValueError('Use at most 5,000 mapping rows across workbooks.')

        def read(*names):
            matches = [i for i, name in enumerate(headers) if name in names]
            if len(matches) > 1:
                raise ValueError(f'Duplicate {names[0]} column.')
            if not matches:
                return None
            cell = row[matches[0]]
            if cell.data_type in ('e', 'f'):
                raise ValueError(f'Use a literal {names[0]} cell, not a formula or error.')
            return cell.value

        try:
            kind = self.field('source', source, read('sourcetype', 'sourcedatatype'),
                              read('sampleinput', 'inputsample', 'sourcesample'), None)
            copy = re.sub(r'[ _-]', '', rule.casefold()) in ('', 'copy', 'asis', 'direct')
            self.field('target', target, read('targettype', 'targetdatatype'),
                       read('sampleoutput', 'outputsample', 'targetsample'), kind if copy else None)
        except ValueError as exc:
            raise ValueError(f'{sheet} row {index}: {exc}') from exc

    def field(self, role, path, declared, sample, fallback):
        parts = path.removeprefix('$.').strip('/').replace('/', '.').replace('[*]', '[]').split('.')
        if len(parts) > 32 or any(not re.fullmatch(r'[A-Za-z_][\w-]*(?:\[\])?', p) or
                                  p.removesuffix('[]') in ('__proto__', 'constructor', 'prototype') for p in parts):
            raise ValueError(f'Use a JSON field path like order.lines[].qty for {role} {path}.')
        schema, example = self.schemas[role], self.examples[role]
        for part in parts[:-1]:
            name, repeating = part.removesuffix('[]'), part.endswith('[]')
            child = {'type': 'object', 'properties': {}}
            node = schema['properties'].setdefault(name, {'type':'array','items':child} if repeating else child)
            if node['type'] != ('array' if repeating else 'object'):
                raise ValueError(f'Inconsistent structure for {role} {path}. Check [] on every row.')
            schema = node['items'] if repeating else node
            record = example.setdefault(name, [{}] if repeating else {})
            example = record[0] if repeating else record
        leaf = parts[-1]
        if leaf.endswith('[]'):
            raise ValueError(f'Provide a child field under {path}, or attach schemas for scalar arrays.')
        key = role, '.'.join(parts)
        previous = self.fields.get(key)
        declared_name = None
        if declared is not None:
            declared_name = str(declared).strip().casefold().removeprefix('xs:').removeprefix('xsd:')
            kind = TYPES.get(declared_name)
            if not kind:
                raise ValueError(f'Unsupported {role} type for {path}. Use string, integer, number or boolean.')
        elif previous:
            kind = previous[0]
        else:
            kind = fallback or {bool:'boolean', int:'integer', float:'number', str:'string'}.get(type(sample))
            if not kind:
                self.defaults.add(key)
                kind = 'string'
        value = scalar(kind, sample, declared_name)
        if previous:
            if previous[0] != kind or (value is not None and previous[1] is not None and previous[1] != value):
                raise ValueError(f'Conflicting type or example for {role} {path}.')
            if value is None:
                value = previous[1]
        elif leaf in schema['properties']:
            raise ValueError(f'{role} {path} is already a structure.')
        schema['properties'][leaf] = {'type': kind}
        example[leaf] = value
        self.fields[key] = kind, value
        return kind

    def documents(self):
        if not self.rows:
            raise ValueError('Choose a mapping worksheet with Source, Target and Transformation Rule columns.')
        for role, schema in self.schemas.items():
            yield role, json.dumps(schema, ensure_ascii=False).encode()
        self.notes.append(f'Generated two JSON schemas from {self.rows} mapping rows. Review types and repeating paths.')
        if self.defaults:
            self.notes.append('Defaulted to string without type evidence: ' +
                              ', '.join(f'{role} {path}' for role,path in sorted(self.defaults)[:12]))

    def example(self):
        result = None
        for role, data in self.examples.items():
            if any(value is None for (side, _), (_, value) in self.fields.items() if side == role):
                self.notes.append('Complete Sample Input to test the mapping.' if role == 'source' else
                                  'Complete Sample Output for exact output comparison.')
                break
            content = dumps_exact(data, ensure_ascii=False, allow_nan=False)
            if len(content.encode()) > 262144:
                self.notes.append(f'Workbook {role} sample exceeds 256 KiB. Supply a smaller test fixture.')
                break
            if role == 'source':
                result = {'name': 'Workbook sample', 'content': content}
            else:
                result['expected'] = {'format': 'json', 'content': content}
        return result
