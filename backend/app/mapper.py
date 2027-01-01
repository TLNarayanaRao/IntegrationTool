from __future__ import annotations
import ast
import logging
import base64, calendar, hashlib, json, math, re, urllib.parse, uuid
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
import ipaddress
import time as clock
import asyncio
import threading
from decimal import Decimal, ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, ROUND_DOWN, localcontext
from difflib import SequenceMatcher
from fractions import Fraction
from functools import lru_cache
from typing import Any
from xml.etree import ElementTree

_OMIT = object()
_PATH_MISSING = object()


DEFAULT_MAX_STEPS = 10_000_000


class MappingExecutionLimit(ValueError):
    """An execution-wide guard that field recovery must not suppress."""


class MappingRuleFailures(ValueError):
    """Field-level diagnostics collected while testing a visual mapping."""

    def __init__(self, errors, truncated):
        self.errors = list(errors)
        self.truncated = truncated
        texts = self.texts()
        super().__init__(texts[0] if len(texts) == 1 else f'{"at least " if truncated else ""}{len(texts)} errors'
                         + ''.join(f'\n{number}. {text}' for number, text in enumerate(texts, 1)))

    def texts(self):
        return [item['message'] if item['message'].startswith(item['target'] + ':') else f'{item["target"]}: {item["message"]}'
                for item in self.errors]


class MappingReport(dict):
    """Asks ``execute`` to go on after a failed rule and report every failure.

    ``sample`` is a Map & Test, which also lists the failures its error policy handled.
    ``validate`` checks the rules that did work against the target schema as well."""

    def __init__(self, *, sample=False, validate=True):
        super().__init__()
        self.sample, self.validate = sample, validate
        self.limit = 100 if sample else 1000


def execute_reported(document, mappings, options=None):
    """``execute`` whose fault names every failed rule. Only a failed mapping is evaluated again."""
    try:
        return execute(document, mappings, options)
    except (MappingExecutionLimit, MemoryError, RecursionError):
        raise
    except Exception as error:
        complete = _complete_report(error, document, mappings, options or {})
        if complete is None:
            raise
        raise complete from error


def _complete_report(error, document, mappings, options):
    """The report of all failures, or None when ``error`` already is the whole story."""
    if getattr(error, '_minaComplete', False) or options.get('xmlStylesheet') or options.get('generatedXmlBinding'):
        return None
    try:
        execute(document, mappings, {**options, '_mappingDiagnostics': MappingReport(
            validate=options.get('_reportSchema', options.get('validateOutput', True)))})
    except MappingRuleFailures as failures:
        texts = failures.texts()
    except Exception:  # noqa: BLE001 - the first error is reported
        return None
    else:
        return None
    if len(texts) < 2:
        return None
    from .input_report import ValueErrors, report
    fault = report('Mapping failed', texts, fault_type=getattr(error, 'fault_type', None) or type(error).__name__,
                   cause=getattr(error, 'cause', None), kind=ValueErrors)
    fault.code = getattr(error, 'code', '') or ''
    return fault


def _errors_elsewhere(found, failed):
    """Schema errors that are not just a result of the fields in ``failed`` being absent."""
    # A failed list item leaves the list, so the positions of the others are not known.
    failed = {re.sub(r'(?:\[\d+\])+$', '', path) for path in failed}
    related = lambda one, other: one == other or one.startswith((other + '.', other + '['))
    for text in found:
        path, colon, message = text.partition(': ')
        if colon and path != 'result' and not any(related(path, other) or related(other, path) for other in failed):
            yield {'target': path, 'source': '', 'message': 'Schema: ' + message, 'functions': []}


def input_mapping_fault(error, failures):
    """The fault for the (field, error) pairs of an activity's Input mappings; None when no field is known."""
    if not failures:
        return None
    if len(failures) == 1:
        target, only = failures[0]
        if type(only) is RuntimeError and not str(only).startswith(target + ':'):
            return RuntimeError(f'{target}: {only}')
        named = _field_error(only, target)
        return None if named is only else named
    from .input_report import ValueErrors, report
    texts = []
    for target, item in failures:
        message = str(item.args[0]) if isinstance(item, KeyError) and item.args else str(item) or type(item).__name__
        if isinstance(item, TypeError) and message.startswith(('float()', 'int()')) and 'NoneType' in message:
            message = 'Expected a number, but a source value is missing or null.'
        texts.append(message if message.startswith(target + ':') else f'{target}: {message}')
    fault = report('Input mapping failed', texts, fault_type=getattr(error, 'fault_type', None) or type(error).__name__,
                   cause=getattr(error, 'cause', None), kind=ValueErrors)
    fault.code = getattr(error, 'code', '') or ''
    return fault


def _contract_failure(errors):
    title = 'Target schema validation failed'
    if len(errors) == 1:
        return ValueError(f'{title}: {errors[0]}')
    from .input_report import value_report
    failure = value_report(title, errors)
    failure._minaComplete = True
    return failure


_FIELD_ERROR_TYPES = (ValueError, TypeError, ZeroDivisionError, ArithmeticError, OverflowError, KeyError, IndexError)


def _field_error(error, target, loops=(), frames=()):
    """The same error naming its target field, with loop positions: rows[2].lines[1].amount: ...

    Map & Test reports this path for each failing field; Run, Debug and the exported engine stop at
    the first failure and now name it too. The exception class is kept for Catch `cause` matching."""
    if not target or type(error) not in _FIELD_ERROR_TYPES or getattr(error, '_minaMappingTarget', False):
        return error
    ancestors = sorted({str(loop.get('target') or '').strip('.') for loop in loops if not loop.get('duplicateOf')}
                       - {''}, key=len)
    ancestors = [path for path in ancestors if target == path or target.startswith(path + '.')]
    path, offset = '', 0
    for loop_target, frame in zip(ancestors, frames):
        path += target[offset:len(loop_target)] + f'[{frame[3]}]'
        offset = len(loop_target)
    path += target[offset:]
    message = str(error.args[0]) if isinstance(error, KeyError) and error.args else str(error)
    if message.startswith((target + ':', path + ':')):
        return error
    wrapped = type(error)(f'{path}: {message}')
    wrapped._minaMappingTarget = True
    wrapped.__cause__ = error
    return wrapped


def pattern_matches(pattern, value, full=False):
    """Bound untrusted pattern matching; never fall back to unbounded re."""
    try: import regex
    except ImportError as error: raise ValueError('Pattern validation requires the regex package') from error
    if len(pattern) > 8192: raise ValueError('Schema pattern exceeds 8192 characters')
    try: return bool((regex.fullmatch if full else regex.search)(pattern, value, timeout=.1))
    except TimeoutError as error: raise ValueError('Schema pattern matching timed out') from error
    except regex.error as error: raise ValueError(f'Invalid schema pattern: {error}') from error

def format_valid(value, kind):
    """Assert commonly used wire formats. Unknown annotations remain annotations."""
    try:
        if kind == 'date': return bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)) and bool(date.fromisoformat(value))
        if kind in ('time', 'date-time'):
            if kind == 'date-time':
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})', value): return False
                return datetime.fromisoformat(value.upper().replace('Z', '+00:00')).tzinfo is not None
            if not re.fullmatch(r'\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})', value): return False
            return time.fromisoformat(value.upper().replace('Z', '+00:00')).tzinfo is not None
        if kind in ('ipv4', 'ipv6'): return ipaddress.ip_address(value).version == (4 if kind == 'ipv4' else 6)
        if kind == 'uuid': return bool(re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', value)) and bool(uuid.UUID(value))
        if kind == 'email': return len(value) <= 254 and bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value))
        if kind == 'hostname': return len(value.rstrip('.')) <= 253 and all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label) for label in value.rstrip('.').split('.'))
        if kind == 'uri': return bool(urllib.parse.urlsplit(value).scheme) and not any(char.isspace() for char in value)
    except (ValueError, OverflowError): return False
    return True


async def execute_async(document, mappings, options=None):
    """Keep workflow control responsive and stop evaluation after cancellation."""
    cancelled = threading.Event()
    options = dict(options or {})
    previous = options.get('_cancelled')
    options['_cancelled'] = lambda: cancelled.is_set() or callable(previous) and previous()
    try: return await asyncio.to_thread(execute_reported, document, mappings, options)
    except asyncio.CancelledError:
        cancelled.set()
        raise

SYNONYMS = {
    'id': {'identifier', 'number', 'no', 'key'}, 'name': {'label', 'title'},
    'customer': {'client', 'account', 'buyer'}, 'amount': {'total', 'value', 'price'},
    'address': {'location'}, 'phone': {'telephone', 'mobile'}, 'postal': {'zip'},
    'created': {'creation', 'createdat'}, 'updated': {'modified', 'updatedat'},
}

def _tokens(value: str) -> set[str]:
    words = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', value).lower().replace('_', ' ').replace('-', ' ').split()
    expanded = set(words)
    for word in words:
        for key, values in SYNONYMS.items():
            if word == key or word in values: expanded |= {key, *values}
    return expanded

def local_schema_target(root, reference):
    """Resolve a URI-fragment JSON Pointer within an already loaded schema."""
    if not isinstance(reference, str) or not reference.startswith('#'):
        raise ValueError('only local JSON schema references are supported')
    fragment = reference[1:]
    if re.search(r'%(?![0-9A-Fa-f]{2})', fragment):
        raise ValueError('invalid percent escape in schema reference')
    pointer = urllib.parse.unquote(fragment, errors='strict')
    if not pointer:
        return root
    if not pointer.startswith('/'):
        raise ValueError('local schema reference must be a JSON Pointer')
    value = root
    for token in pointer[1:].split('/'):
        if re.search(r'~(?![01])', token):
            raise ValueError('invalid JSON Pointer escape in schema reference')
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list):
            if not re.fullmatch(r'0|[1-9][0-9]*', token):
                raise ValueError('invalid array index in schema reference')
            value = value[int(token)]
        else:
            value = value[token]
    return value


def flatten_schema(schema: Any, path: str = '', repeating: bool = False, repeat_path: str = '', _root=None, _active=()) -> list[dict[str, Any]]:
    """Accept JSON Schema, a sample JSON value, or a compact field-list schema."""
    fields: list[dict[str, Any]] = []
    if isinstance(schema, str) and schema.strip():
        try: return flatten_schema(json.loads(schema), path, repeating, repeat_path)
        except (ValueError, TypeError):
            try:
                root = ElementTree.fromstring(schema)
                def local(element): return element.tag.rsplit('}', 1)[-1]
                types = {child.attrib.get('name'): child for child in root if local(child) in ('complexType', 'simpleType')}
                elements = {child.attrib.get('name'): child for child in root if local(child) == 'element'}
                def walk(element, current_path='', inherited_repeat=False, inherited_repeat_path='', active=(), optional=False, group_repeat=False):
                    rows = []
                    if local(element) not in ('element', 'attribute'): return rows
                    name = element.attrib.get('name') or element.attrib.get('ref', '').split(':')[-1]
                    if not name: return rows
                    declaration = elements.get(element.attrib.get('ref', '').split(':')[-1], element)
                    type_name = declaration.attrib.get('type', '').split(':')[-1]
                    current = f'{current_path}.{("@" if local(element) == "attribute" else "")}{name}'.strip('.')
                    repeated = inherited_repeat or group_repeat or element.attrib.get('maxOccurs', '1') not in ('0', '1')
                    current_repeat = current if repeated and not inherited_repeat else inherited_repeat_path
                    direct = []
                    def declarations(container, visited=(), choice=False, repeat=False):
                        if id(container) in visited: return
                        visited = (*visited, id(container))
                        for child in container:
                            if local(child) in ('element', 'attribute'): direct.append((child, choice, repeat))
                            else:
                                # A choice arm, or anything in an optional group, is not required on its own;
                                # a repeating sequence/choice repeats its members.
                                kind = local(child)
                                nested_choice = choice or kind == 'choice' or kind in ('sequence', 'all', 'group') and child.attrib.get('minOccurs') == '0'
                                nested_repeat = repeat or kind in ('sequence', 'choice', 'group') and child.attrib.get('maxOccurs', '1') not in ('0', '1')
                                if kind == 'extension':
                                    base = types.get(child.attrib.get('base', '').split(':')[-1])
                                    if base is not None: declarations(base, visited, nested_choice, nested_repeat)
                                declarations(child, visited, nested_choice, nested_repeat)
                    complex_type = next((child for child in declaration if local(child) == 'complexType'), None)
                    if complex_type is None and type_name not in active: complex_type = types.get(type_name)
                    if complex_type is not None: declarations(complex_type)
                    def xsd_name(value):
                        simple_type = types.get(value)
                        if simple_type is not None:
                            restriction = next((node for node in simple_type.iter() if local(node) == 'restriction'), None)
                            if restriction is not None: value = restriction.attrib.get('base', 'string').split(':')[-1]
                        return {'decimal':'number','double':'number','float':'number','int':'integer','long':'integer','dateTime':'string'}.get(value, value)
                    # <amount currency="EUR">5</amount>: the text next to the attributes is a value of its own.
                    simple = next((child for child in complex_type if local(child) == 'simpleContent'), None) if complex_type is not None else None
                    if simple is not None and direct:
                        base = next((child.attrib.get('base', 'string') for child in simple if local(child) in ('extension', 'restriction')), 'string').split(':')[-1]
                        rows.append({'path': f'{current}.#text', 'name': '#text', 'type': xsd_name(base), 'required': False, 'nillable': False, 'repeating': repeated, 'repeatPath': current_repeat})
                    if direct:
                        for child, child_optional, child_repeat in direct:
                            rows.extend(walk(child, current, repeated, current_repeat, (*active, type_name), optional or child_optional, child_repeat))
                    else:
                        normalized = xsd_name(declaration.attrib.get('type', 'string').split(':')[-1])
                        rows.append({'path': current, 'name': ('@' if local(element) == 'attribute' else '') + name, 'type': normalized, 'required': element.attrib.get('use') == 'required' if local(element) == 'attribute' else not optional and element.attrib.get('minOccurs', '1') != '0', 'nillable': declaration.get('nillable') in ('true', '1'), 'repeating': repeated, 'repeatPath': current_repeat})
                    return rows
                selected=root.get('{urn:mina:schema-selection}element')
                top = next((child for child in root if local(child) == 'element' and (not selected or child.get('name')==selected.rsplit('}',1)[-1])), None)
                return walk(top, path, repeating, repeat_path) if top is not None else []
            except ElementTree.ParseError: return []
    if _root is None: _root = schema
    def resolve(node, active):
        while isinstance(node, dict) and '$ref' in node:
            reference = node['$ref']
            if reference in active: return {}, active
            try:
                resolved = local_schema_target(_root, reference)
            except (KeyError, IndexError, TypeError, ValueError): return {}, active
            if not isinstance(resolved, dict): return {}, active
            node = {**resolved, **{key: value for key, value in node.items() if key != '$ref'}}
            active = (*active, reference)
        if isinstance(node, dict) and isinstance(node.get('allOf'), list) and all(isinstance(part, dict) for part in node['allOf']):
            # Every part of allOf describes the same value.
            merged, properties, required, used = {}, {}, [], active
            for part in (*node['allOf'], {key: value for key, value in node.items() if key != 'allOf'}):
                part, part_active = resolve(part, active)
                used = (*used, *(item for item in part_active if item not in used))
                merged.update(part)
                properties.update(part['properties'] if isinstance(part.get('properties'), dict) else {})
                required += part['required'] if isinstance(part.get('required'), list) else []
            node, active = {**merged, **({'properties': properties} if properties else {}), 'required': required}, used
        return node, active
    def is_kind(node, kind):
        """The type itself, or the type or null."""
        value = node.get('type')
        return value == kind or isinstance(value, list) and kind in value and set(map(str, value)) <= {kind, 'null'}
    schema, _active = resolve(schema, _active)
    if len(_active) > 32: return []
    if isinstance(schema, dict) and is_kind(schema, 'array') and isinstance(schema.get('items'), dict):
        definition, item_active = resolve(schema['items'], _active)
        return flatten_schema(definition, path, True, path, _root, item_active) if is_kind(definition, 'object') or 'properties' in definition else []
    if isinstance(schema, dict) and ('properties' in schema or is_kind(schema, 'object')):
        required = {name for name in schema['required'] if isinstance(name, str)} if isinstance(schema.get('required'), list) else set()
        for name, child in (schema.get('properties') or {}).items():
            child_path = f'{path}.{name}'.strip('.')
            child, child_active = resolve(child, _active)
            child_repeating = isinstance(child, dict) and is_kind(child, 'array')
            definition, child_active = resolve(child.get('items', {}) if child_repeating else child, child_active)
            next_repeat_path = child_path if child_repeating else repeat_path
            if isinstance(definition, dict) and (is_kind(definition, 'object') or 'properties' in definition): fields.extend(flatten_schema(definition, child_path, repeating or child_repeating, next_repeat_path, _root, child_active))
            else: fields.append({'path': child_path, 'name': name, 'type': ('|'.join(definition['type']) if isinstance(definition.get('type'), list) else definition.get('type', 'any')) if isinstance(definition, dict) else type(definition).__name__, 'required': name in required, 'repeating': repeating or child_repeating, 'repeatPath': next_repeat_path})
        return fields
    if isinstance(schema, dict):
        for name, child in schema.items():
            child_path = f'{path}.{name}'.strip('.')
            if isinstance(child, dict): fields.extend(flatten_schema(child, child_path, repeating, repeat_path))
            elif isinstance(child, list) and child and isinstance(child[0], dict): fields.extend(flatten_schema(child[0], child_path, True, child_path))
            else: fields.append({'path': child_path, 'name': name, 'type': type(child).__name__, 'required': False, 'repeating': repeating, 'repeatPath': repeat_path})
    elif isinstance(schema, list) and schema and isinstance(schema[0], dict): fields.extend(flatten_schema(schema[0], path, True, path))
    return fields

def recommend(source_schema: Any, target_schema: Any, threshold: float = 0.7, weights: dict | None = None,
              learned=None, *, source_scope='', target_scope='', source_level=4, target_level=4,
              exact_names=False) -> list[dict]:
    weights = weights or {'linguistic': .5, 'type': .2, 'ancestor': .2, 'cardinality': .1}
    def fields(schema, scope, level):
        if not isinstance(scope, str) or type(level) is not int or not 1 <= level <= 10:
            raise ValueError('DataCompose matching levels must be whole numbers from 1 to 10')
        rows = flatten_schema(schema)
        if not scope:
            return rows
        prefix = scope + '.'
        return [row for row in rows if row['path'] == scope or
                (row['path'].startswith(prefix) and row['path'][len(prefix):].count('.') < level)]
    sources = fields(source_schema, source_scope, source_level)
    targets = fields(target_schema, target_scope, target_level)
    if len(sources) * len(targets) > 5_000_000:
        raise ValueError('Select a source or target branch to narrow the mapping search')
    result = []
    linguistic_cache, ancestor_cache, token_cache = {}, {}, {}
    def tokens(name):
        if name not in token_cache: token_cache[name] = _tokens(name)
        return token_cache[name]
    for target in targets:
        candidates = []
        learned_source = (learned or {}).get(target['path'])
        for source in sources:
            source_name, target_name = source['name'].lower(), target['name'].lower()
            if exact_names and source_name != target_name:
                continue
            pair = (source_name, target_name)
            if pair not in linguistic_cache:
                st, tt = tokens(source_name), tokens(target_name)
                linguistic_cache[pair] = max(SequenceMatcher(None, source_name, target_name).ratio(), len(st & tt) / max(1, len(st | tt)))
            linguistic = linguistic_cache[pair]
            type_score = 1 if source['type'] == target['type'] else (.55 if {source['type'], target['type']} <= {'integer','number','float'} else .2)
            sp, tp = source['path'].split('.')[:-1], target['path'].split('.')[:-1]
            ancestors = ('.'.join(sp).lower(), '.'.join(tp).lower())
            if ancestors not in ancestor_cache: ancestor_cache[ancestors] = SequenceMatcher(None, *ancestors).ratio() if sp and tp else .5
            ancestor = ancestor_cache[ancestors]
            cardinality = 1 if source.get('repeating') == target.get('repeating') else (.65 if source.get('required') == target.get('required') else .35)
            score = linguistic*weights.get('linguistic',.5)+type_score*weights.get('type',.2)+ancestor*weights.get('ancestor',.2)+cardinality*weights.get('cardinality',.1)
            candidates.append((score, {'source': source['path'], 'score': 100.0 if exact_names else round(score*100, 1), 'sourceType': source['type'], 'sourceRepeating': bool(source.get('repeating')), 'sourceRepeatPath': source.get('repeatPath', ''), 'learned': source['path'] == learned_source}))
        candidates.sort(key=lambda x: (x[1]['learned'], x[0]), reverse=True)
        top = [entry for _, entry in candidates[:3]]
        selected = top[0] if top and (top[0]['learned'] or top[0]['score'] >= threshold*100) else None
        result.append({'target': target['path'], 'targetType': target['type'], 'targetRepeating': bool(target.get('repeating')), 'targetRepeatPath': target.get('repeatPath', ''), 'selected': selected['source'] if selected else None, 'sourceRepeating': bool(selected and selected.get('sourceRepeating')), 'sourceRepeatPath': selected.get('sourceRepeatPath', '') if selected else '', 'operator': 'for-each' if selected and selected.get('sourceRepeating') and target.get('repeating') else None, 'confidence': top[0]['score'] if top else 0, 'alternatives': top})
    return result

def _path_tokens(text: str) -> tuple[str, tuple[tuple[str, bool, int | None], ...]]:
    """Prepare path tokens and literal dotted-key candidates. ``orders[*].id`` means every order, as ``orders.id`` does."""
    text = text.replace('[*]', '')
    tokens = []
    for name, index in re.findall(r'([^\.\[\]]+)|\[(-?\d+)\]', text):
        tokens.append((name or index, bool(index)))
    dotted = '.'.join(token for token, _ in tokens)
    offset = len(dotted) + 1
    literal = True
    result = []
    for token, bracket in reversed(tokens):
        offset -= len(token) + 1
        literal &= not bracket
        result.append((token, bracket, offset if literal else None))
    return dotted, tuple(reversed(result))


_cached_path_tokens = lru_cache(maxsize=2048)(_path_tokens)


def get_path(value: Any, path: str, missing=None, *, single=False, flatten=False):
    """Read a dotted path. ``flatten`` gives XPath sequence semantics for a path
    that crosses arrays (orders.lines -> every line of every order), which is
    what a repeating mapping iterates."""
    text = str(path or '').strip().removeprefix('${').removesuffix('}')
    dotted, tokens = (_cached_path_tokens if len(text) <= 256 else _path_tokens)(text)
    if not tokens: return value
    if len(tokens) == 1 and isinstance(value, dict):
        return value.get(tokens[0][0], missing)
    def walk(current, index):
        if index == len(tokens): return current
        part, bracket_index, literal_offset = tokens[index]
        if isinstance(current, list):
            if bracket_index and part.startswith('-'):
                # [-1] is the last item, [-2] the one before it.
                position = len(current) + int(part)
                if position < 0: return missing
                return walk(current[position], index + 1)
            if not part.isdecimal():
                if single:
                    raise ValueError(f'{path}: select an array item with a one-based position such as [1]')
                # XPath-style traversal through a sequence preserves the sequence.
                values = [walk(item, index) for item in current]
                if flatten:
                    sequence = []
                    for item in values:
                        if isinstance(item, list): sequence.extend(item)
                        elif item is not missing and item is not None: sequence.append(item)
                    return sequence
                return values if missing is None else [value for value in values if value is not missing]
            # BW/XPath positions are one-based: book[1] is the first book.
            position = int(part) - 1 if bracket_index else int(part)
            if position < 0 or position >= len(current): return missing
            current = current[position]
        elif isinstance(current, dict):
            if literal_offset is not None:
                literal_key = dotted[literal_offset:]
                literal_value = current.get(literal_key, _PATH_MISSING)
                if literal_value is not _PATH_MISSING: return literal_value
            current = current.get(part, _PATH_MISSING)
            if current is _PATH_MISSING: return missing
        else: return missing
        return walk(current, index + 1)
    return walk(value, 0)

def property_value(properties, path, missing='', _depth=0, *, flatten=False):
    """The value of ``${properties.<path>}``.

    A path below a JSON property (limits.max) reads inside it, and a
    property whose value refers to another property gives that one's value."""
    properties = properties or {}
    value = missing
    if path in properties:
        value = properties[path]
    else:
        cut = max(path.rfind('.'), path.rfind('['))
        while cut > 0:
            if isinstance(properties.get(path[:cut]), (dict, list)):
                value = get_path({'value': properties[path[:cut]]}, 'value' + path[cut:], missing, flatten=flatten)
                break
            cut = max(path.rfind('.', 0, cut), path.rfind('[', 0, cut))
    if isinstance(value, str) and '${' in value and _depth < 5:
        return fill_properties(value, properties, _depth + 1)
    return value

def fill_properties(text, properties, _depth=0):
    """Text with its ``${properties.x}`` and ``${connections.x}`` references filled in.

    One reference on its own keeps the type of the property. Other
    references, and a connection name no property has, stay as they are."""
    def known(body):
        return body.startswith('properties.') or body.startswith('connections.') and body in (properties or {})
    def read(body):
        return property_value(properties, body.removeprefix('properties.'), '', _depth)
    whole = re.fullmatch(r'\$\{([^{}]+)\}', text)
    if whole:
        return read(whole[1]) if known(whole[1]) else text
    return re.sub(r'\$\{([^{}]+)\}', lambda match: _text(read(match[1])) if known(match[1]) else match[0], text)


# Field names may use any script and emojis, so every character past ASCII is part of a name.
# A focus is (item, group, grouping key, one-based position, source parent). An ordinary
# nested loop inherits its enclosing group but establishes its own item focus.
_FOCUS_PATH = re.compile(
    r'(?P<head>current\(\)|current-element\(\)|current-group\(\)|current-grouping-key\(\)|parent-item\(\)|position\(\)|\.\.|\.)'
    r'(?P<tail>(?:\[\d+\])*(?:/[\w@#%~.:\x80-\U0010ffff-]+(?:\[\d+\])*)*)$'
)


def is_loop_focus_expression(text):
    return isinstance(text, str) and _FOCUS_PATH.fullmatch(text.strip()) is not None


def _nested_leaves(values):
    """All values of nested lists: the prices of all lines of all orders. A parent without children adds nothing."""
    result = []
    for item in values:
        if isinstance(item, (list, tuple)):
            result += _nested_leaves(item) if any(isinstance(child, (list, tuple)) for child in item) else item
        elif item is not None: result.append(item)
    return result


@lru_cache(maxsize=512)
def _record_source(selection):
    # These functions retain whole records, even when they reorder or discard rows.
    # A projection (pluck, aggregate, join, etc.) has a different item shape.
    for _ in range(32):
        call = _function_call(selection)
        if not call or not call[2] or call[1] not in (
                'filterby', 'sortby', 'reverse', 'sort', 'subsequence', 'distinctvalues',
                'deduplicaterecords', 'top'):
            break
        selection = call[2][0]
    return selection


def mapping_collection_path(expression, enclosing='', *, group_source='', allow_bare=False, ancestors=()):
    selection = str(expression or '').strip()
    if selection.endswith(')'):
        selection = (_record_source if len(selection) <= 512 else _record_source.__wrapped__)(selection)
    if selection == 'current-group()':
        return group_source
    match = _FOCUS_PATH.fullmatch(selection)
    if match and match['head'] in ('.', 'current()', 'current-element()', '..', 'parent-item()'):
        offset = 2 if match['head'] in ('..', 'parent-item()') else 1
        tail = match['tail']
        while tail == '/..' or tail.startswith('/../'):
            offset += 1
            tail = tail[3:]
        if offset > 1:
            if offset <= len(ancestors):
                enclosing = ancestors[-offset]
            elif ancestors and offset == len(ancestors) + 1 and match['head'] != 'parent-item()':
                enclosing = _clean_path(mapping_source_parent(ancestors[0]))
            else:
                return ''
        if enclosing:
            return enclosing + tail.replace('/', '.')
    reference = re.fullmatch(r'\$\{([^}]+)\}', selection)
    if reference:
        return reference[1]
    if allow_bare and re.fullmatch(r'[\w@#%~:\x80-\U0010ffff-]+(?:\[(?:-?\d+|\*)\]|\.[\w@#%~:\x80-\U0010ffff-]+)*', selection):
        return selection
    return ''


def mapping_source_parent(path):
    parent = re.sub(r'\[\d+\]$', '', path) if path.endswith(']') else path.rpartition('.')[0]
    if parent and parent != path:
        return '${' + parent + '}'
    return None


def mapping_group_identity(key):
    """Hashable JSON identity. Object order is irrelevant and booleans aren't numbers."""
    if isinstance(key, dict):
        return dict, frozenset((name, mapping_group_identity(item)) for name, item in key.items())
    if isinstance(key, (list, tuple)):
        return type(key), tuple(mapping_group_identity(item) for item in key)
    if type(key) is float and math.isfinite(key):
        return 'number', Decimal(str(key))  # 19.99 from JSON is the 19.99 of a NUMERIC column
    if type(key) in (int, float) or isinstance(key, Decimal):
        return 'number', key
    if isinstance(key, (date, time)):
        return str, _text(key)  # a DATE column and the same date in JSON, XML or a literal
    return type(key), key if isinstance(key, (bool, str, type(None), bytes)) else str(key)


def activity_group_focus(context):
    focus = context.get('_iterationFocus')
    return tuple(frame for frame in focus.values() if isinstance(frame, tuple) and len(frame) == 5) if isinstance(focus, dict) else ()


def mapping_group_source(frames, source_paths):
    group = frames[-1][1] if frames else None
    if group is not None:
        return next((path for frame, path in zip(frames, source_paths) if frame[1] is group), '')
    return ''


def order_mapping_iterations(iterations, rule, evaluate_key):
    expression = rule.get('sortBy')
    if not expression:
        return iterations
    ranked, missing = [], []
    for position, iteration in enumerate(iterations, 1):
        key = evaluate_key(expression, iteration, position)
        if key is None:
            missing.append(iteration)
            continue
        if isinstance(key, bool):
            rank = (0, key)
        elif isinstance(key, (int, float)) and (isinstance(key, int) or math.isfinite(key)):
            rank = (1, key)
        elif isinstance(key, Decimal) and key.is_finite():
            rank = (1, key)  # exact amounts sort with ints and floats
        elif isinstance(key, str):
            rank = (2, key)
        else:
            raise ValueError(f"{rule['target']}: Sort key must be a finite number, string, boolean, or null")
        ranked.append((rank, iteration))
    ranked.sort(key=lambda entry: entry[0], reverse=rule.get('sortOrder') == 'descending')
    return [iteration for _, iteration in ranked] + missing


def mapping_loop_bindings(rule):
    bindings = rule.get('loopVariables') or []
    if not isinstance(bindings, list) or len(bindings) > 32:
        raise ValueError('A loop accepts up to 32 mapping variables')
    seen = {'current', 'currentGroup', 'groupKey', 'currentElement', 'currentIndex'}
    for entry in bindings:
        name = entry.get('name') if isinstance(entry, dict) else None
        expression = entry.get('expression') if isinstance(entry, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_][\w-]*', name) or name in seen:
            raise ValueError(f'Invalid, duplicate, or reserved mapping variable name: {name!r}')
        if not isinstance(expression, str) or not expression.strip():
            raise ValueError(f'Mapping variable {name!r} needs a value expression')
        seen.add(name)
        yield name, expression


@lru_cache(maxsize=4096)
def _focus_parts(text: str):
    match = _FOCUS_PATH.fullmatch(text)
    return match.group('head', 'tail') if match else None


def resolve_loop_focus(text, frames):
    # Called for every source of every record: parse each focus text once.
    parts = _focus_parts(text) if isinstance(text, str) and len(text) <= 512 else (
        (lambda match: match.group('head', 'tail') if match else None)(_FOCUS_PATH.fullmatch(text)))
    if not parts:
        return False, None
    head, tail = parts
    if head == 'position()':
        return True, frames[-1][3] if frames and not tail else None
    if head == 'current-grouping-key()':
        key = frames[-1][2] if frames else None
        return True, key if key is not _OMIT and not tail else None
    if head == 'current-group()':
        value = frames[-1][1] if frames else None
        return True, get_path(value if value is not None else [], tail.replace('/', '.'))
    offset = 2 if head in ('..', 'parent-item()') else 1
    while tail == '/..' or tail.startswith('/../'):
        offset += 1
        tail = tail[3:]
    if len(frames) >= offset:
        value = frames[-offset][0]
    elif frames and offset == len(frames) + 1 and head != 'parent-item()':
        value = frames[0][4]
    else:
        value = None
    return True, get_path(value, tail.replace('/', '.'))


def set_path(target: dict, path: str, value: Any, *, owned=False):
    parts = path.strip('.').split('.')
    current = target
    for index, part in enumerate(parts[:-1]):
        current = current.setdefault(part, {})
        if not isinstance(current, dict):
            parent = '.'.join(parts[:index + 1])
            raise ValueError(f'{path}: cannot map a child of non-object target {parent}')
    current[parts[-1]] = _copy_value(value) if not owned and isinstance(value, (dict, list, tuple)) else value

def _arithmetic_operand(value):
    if value is None or isinstance(value, str) and not value.strip():
        raise ValueError('Expected a number, but a source value is missing or empty. '
                         'Use default(value, 0) to supply one.')
    if type(value) is int or isinstance(value, str) and re.fullmatch(r'[+-]?\d+', value.strip()):
        return int(value)
    if isinstance(value, Decimal):
        if not value.is_finite(): raise ValueError('Expected a finite decimal number')
        return value
    if isinstance(value, str):
        # Numeric text that a float would round (12345678901234567.89) stays exact.
        number = float(value)
        if math.isfinite(number) and _NUMERIC_TEXT.fullmatch(value.strip()):
            exact = Decimal(value.strip())
            if Decimal(repr(number)) != exact: return exact
    else:
        number = float(value)
    # "inf", "nan" and "1e999" would otherwise turn into NaN results (mod) or raw overflow errors (floor).
    if not math.isfinite(number): raise ValueError('Expected a finite number')
    return number


def _exact_number(value: Decimal):
    """Return a float when it holds the Decimal exactly, otherwise the Decimal."""
    if not value.is_finite(): raise ValueError('The mapping produced a non-finite number. JSON requires a finite number.')
    number = float(value)
    return number if math.isfinite(number) and Decimal(repr(number)) == value else value


_MAX_INTEGER_BITS = 13_607  # about 4096 decimal digits, the same bound as integer()


def _bounded_integer(value):
    """Exact integer arithmetic is unbounded in Python; keep results serializable (4096 digits)."""
    if type(value) is int and value.bit_length() > _MAX_INTEGER_BITS:
        raise ValueError('The result has more than 4096 digits')
    return value


def _position_number(value, label):
    """A substring position or length: XPath rounds it half up (1.5 -> 2); numeric text is accepted."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f'substring {label} must be a number')
    number = _arithmetic_operand(value)
    if type(number) is int: return number
    exact = Decimal(repr(number)) if type(number) is float else number
    return math.floor(exact + Decimal('0.5'))


def _decimal_float(value: Decimal) -> float:
    """Nearest float to an exact decimal result; JSON needs a finite number."""
    number = float(value)
    if not math.isfinite(number): raise ValueError('The mapping produced a non-finite number. JSON requires a finite number.')
    return number


def _decimal_pair(left, right):
    """Use exact Decimal arithmetic when either operand is a Decimal."""
    if isinstance(left, Decimal) or isinstance(right, Decimal):
        convert = lambda item: item if isinstance(item, Decimal) else Decimal(repr(item)) if isinstance(item, float) else Decimal(item)
        return convert(left), convert(right), True
    return left, right, False


def _numeric_values(values):
    """Operands for aggregate functions; any Decimal makes the whole set exact."""
    numbers = [_arithmetic_operand(item) for item in values]
    if any(isinstance(item, Decimal) for item in numbers):
        numbers = [item if isinstance(item, Decimal) else Decimal(repr(item)) if isinstance(item, float) else Decimal(item)
                   for item in numbers]
    return numbers


def _utf8(text) -> bytes:
    from .text_safety import utf8_bytes
    return utf8_bytes(text)


def _text(value) -> str:
    """Text form of a mapped value: JSON spelling for booleans, objects and arrays."""
    if value is None: return ''
    if isinstance(value, str): return value
    if isinstance(value, bool): return 'true' if value else 'false'
    if isinstance(value, (dict, list, tuple)):
        try: from .json_exact import dumps_exact as render
        except ImportError: render = json.dumps
        return render(value, ensure_ascii=False, separators=(',', ':'), default=str)
    if isinstance(value, Decimal) and value.is_finite(): return format(value, 'f')  # 100, not 1E+2
    if isinstance(value, (date, time)): return value.isoformat()  # database and Excel values
    if isinstance(value, (bytes, bytearray)): return base64.b64encode(value).decode('ascii')
    return str(value)


def _lookup_text(value, table) -> str:
    """The key of a lookup table for a value: true finds "true"; a table with the key "True" keeps working."""
    return _text(value) if isinstance(value, bool) and str(value) not in table else str(value)


def _data_operand(value):
    """A database date or time compares as its ISO text."""
    return _text(value) if isinstance(value, (date, time)) else value


def _copy_value(value):
    """Fast deep copy for JSON-shaped mapping values; other objects use deepcopy."""
    kind = type(value)
    if kind is dict: return {key: _copy_value(item) for key, item in value.items()}
    if kind is list: return [_copy_value(item) for item in value]
    if kind in (str, int, float, bool, Decimal) or value is None: return value
    if kind is tuple: return tuple(_copy_value(item) for item in value)
    return deepcopy(value)


def _rounded_operand(value):
    """Keep the float result of the original rounding functions for safe inputs."""
    operand = _arithmetic_operand(value)
    if isinstance(operand, Decimal): return operand
    return operand if type(operand) is int and abs(operand) >= 2 ** 53 else float(operand)


def _round_number(operand, places):
    # If the operand is smaller than half the rounding unit, no power is needed.
    if type(operand) is int and -places * 3 > operand.bit_length():
        return 0
    return round(operand, places)


def _integer_value(value):
    if not isinstance(value, str):
        return int(value)
    if len(value) > 4096:
        raise ValueError('Integer conversion input exceeds 4096 characters')
    try:
        decimal = Decimal(value.strip())
    except ArithmeticError as error:
        raise ValueError(f'Invalid decimal number: {value!r}') from error
    if not decimal.is_finite() or decimal and decimal.adjusted() >= 4096:
        raise ValueError('Integer conversion requires a finite value of at most 4096 digits')
    return int(decimal)


def _date_value(value: Any) -> datetime:
    # Excel cells and database timestamps without a zone are UTC, as the same value written as text.
    if isinstance(value, datetime): return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date): return datetime.combine(value, time(), timezone.utc)
    text = str(value or '').strip().replace('Z', '+00:00')
    try: parsed = datetime.fromisoformat(text)
    except ValueError:
        try: parsed = datetime.strptime(text, '%Y-%m-%d')
        except ValueError:
            shown = str(value)[:64]
            raise ValueError(f'Expected an ISO date or timestamp, received {shown!r}. '
                             'Use parseDate(value, pattern) for other formats.') from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _date_pattern(value: str) -> str:
    pattern = str(value or '%Y-%m-%d')
    for source, target in [('yyyy','%Y'),('MM','%m'),('dd','%d'),('HH','%H'),('mm','%M'),('ss','%S'),('XXX','%z')]: pattern = pattern.replace(source, target)
    return pattern


def _render_xml(value: Any, root_name: str = 'root', pretty: bool = False) -> str:
    """Render the mapper's XML object representation as serialized XML.

    Parsed XML values use ``{root, value}``; ordinary dictionaries use keys
    as element names, ``@name`` for attributes, and ``#text`` for text. Lists
    become repeated sibling elements. This mirrors the Render XML activity so
    mapping expressions and activities produce the same wire format.
    """
    if isinstance(value, dict):
        # Parsed XML activities retain both the object representation and the
        # original wire value.  If a caller passes that envelope back through
        # render-xml, return the XML string rather than serializing the
        # envelope itself.
        for key in ('xmlString', 'xml', 'IDocXML'):
            candidate = value.get(key)
            if isinstance(candidate, (str, bytes)) and str(candidate).lstrip().startswith('<'):
                return candidate.decode() if isinstance(candidate, bytes) else candidate
        if 'root' in value and 'value' in value:
            root_name, value = value['root'], value['value']
    from .data_formats import xml_element_name
    from .text_safety import xml_problem

    def content(item: Any, owner: str) -> str:
        text = _text(item)
        if isinstance(text, str) and (problem := xml_problem(text, owner)):
            raise ValueError(problem)
        return text

    def build(name: str, item: Any):
        element = ElementTree.Element(xml_element_name(re.sub(r'[^\w.-]', '_', str(name)) or 'item'))
        if isinstance(item, dict):
            for key, child in item.items():
                key = str(key)
                # _text: true/false and exact decimals as written, never Python's True/False.
                if key.startswith('@'):
                    element.set(xml_element_name(key[1:], 'attribute'), content(child, f'attribute {key[1:]!r}'))
                elif key == '#text':
                    element.text = content(child, f'element {name!r}')
                elif isinstance(child, list):
                    for entry in child:
                        element.append(build(key, entry))
                else:
                    element.append(build(key, child))
        elif item is not None:
            element.text = content(item, f'element {name!r}')
        return element

    if isinstance(value, list):
        value = {'item': value}
    root = build(root_name or 'root', value)
    if pretty:
        ElementTree.indent(root, space='  ')
    # A parser reads a bare carriage return as a line feed.
    return ElementTree.tostring(root, encoding='unicode').replace('\r', '&#13;')


def _select_records(key, rows, args):
    if not isinstance(rows, list) or not args or not isinstance(args[0], str):
        raise ValueError(f'{key} requires an array of objects and a field path')
    path = args[0].strip()
    if not re.fullmatch(r'[^.\[\]]+(?:\[[1-9][0-9]*\]|\.[^.\[\]]+)*', path):
        raise ValueError(f'{key}: invalid field path {path!r}. Use one-based array positions.')
    mode = args[1] if len(args) > 1 else 'asc'
    if key == 'pluck':
        if len(args) != 1: raise ValueError('pluck requires one field path')
    elif key == 'sortby':
        if len(args) > 2 or mode not in ('asc', 'desc'):
            raise ValueError('sortBy order must be asc or desc')
    elif mode in ('exists', 'missing'):
        if len(args) != 2: raise ValueError(f'{mode} does not take a comparison value')
    elif len(args) != 3 or mode not in ('eq', 'ne', 'gt', 'gte', 'lt', 'lte') or args[2] is None:
        raise ValueError('Use eq, ne, gt, gte, lt or lte with a non-null value, or exists or missing')

    def scalar(value, label):
        if type(value) in (int, float) and (type(value) is int or math.isfinite(value)): return 'number'
        if isinstance(value, Decimal) and value.is_finite(): return 'number'  # exact JSON/NUMERIC amounts
        if isinstance(value, str): return 'text'
        raise ValueError(f'{key} {label}: {path} requires a finite number or text')

    compare = _data_operand(args[2]) if len(args) == 3 else None
    ordered = mode in ('gt', 'gte', 'lt', 'lte')
    kind = scalar(compare, 'comparison') if ordered else None
    wanted = mapping_group_identity(compare) if mode in ('eq', 'ne') else None
    selected, rest = [], []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict): raise ValueError(f'{key} record {i}: expected an object')
        field = get_path(row, path, single=True)
        if key == 'pluck':
            selected.append(field)
            continue
        field = _data_operand(field)
        if key == 'sortby' or ordered:
            if field is not None:
                actual = scalar(field, f'record {i}')
                if kind is not None and actual != kind:
                    raise ValueError(f'{key} record {i}: {path} expected {kind}, received {actual}')
                kind = actual
            if key == 'sortby':
                if field is None: rest.append(row)
                else: selected.append((field, row))
                continue
        if field is None: match = mode == 'missing'
        elif mode == 'exists': match = True
        elif mode == 'missing': match = False
        elif mode in ('eq', 'ne'): match = (mapping_group_identity(field) == wanted) == (mode == 'eq')
        else:
            left, right = _numeric_operands(field, compare, True, True)
            match = left > right if mode == 'gt' else left >= right if mode == 'gte' else left < right if mode == 'lt' else left <= right
        if match: selected.append(row)
        elif key == 'partitionby': rest.append(row)
    if key == 'partitionby': return {'matched': selected, 'unmatched': rest}
    if key == 'sortby':
        selected.sort(key=lambda pair: pair[0], reverse=mode == 'desc')
        return [row for _, row in selected] + rest
    return selected


def _sorted_values(values, descending, name):
    try:
        return sorted(values or [], reverse=descending)
    except TypeError as error:
        kinds = sorted({_condition_type(item) for item in values or []})
        raise ValueError(f'{name} needs values of one comparable type; received {", ".join(kinds)}') from error


def _partition_required(rows, args):
    if not isinstance(rows, list) or len(args) != 1 or not isinstance(args[0], list) or not args[0]:
        raise ValueError('partitionRequired requires records and a nonempty array of field paths')
    paths = args[0]
    if len(paths) > 256 or len(rows) * len(paths) > 1_000_000:
        raise MappingExecutionLimit('partitionRequired exceeds 256 paths or 1000000 checks')
    for path in paths:
        if not isinstance(path, str) or not re.fullmatch(r'[^.\[\]\s]+(?:\[[1-9][0-9]*\]|\.[^.\[\]\s]+)*', path):
            raise ValueError('partitionRequired expects dotted fields with one-based array positions')
    accepted, rejected = [], []
    for position, row in enumerate(rows, 1):
        missing = []
        for path in paths:
            field = get_path(row, path, single=True) if isinstance(row, dict) else None
            if field is None or isinstance(field, str) and not field.strip() or isinstance(field, (list, dict)) and not field:
                missing.append(path)
        if missing:
            rejected.append({'position':position, 'missing':missing, 'record':row})
        else:
            accepted.append(row)
    return {'accepted':accepted, 'rejected':rejected}


def _decimal_operand(value):
    text = str(value).strip()
    if len(text) > 512 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?', text):
        raise ValueError('Expected a finite decimal number of at most 512 characters')
    return Decimal(text)


def _decimal_math(value, args):
    if len(args) not in (3, 4) or args[0] not in ('add','subtract','multiply','divide'):
        raise ValueError('decimalMath expects an operation, second operand, scale and optional rounding mode')
    operation, other, scale = args[:3]
    rounding = args[3] if len(args) == 4 else 'half-even'
    modes = {'half-even':ROUND_HALF_EVEN, 'half-up':ROUND_HALF_UP, 'truncate':ROUND_DOWN}
    if type(scale) is not int or not 0 <= scale <= 28 or not isinstance(rounding, str) or rounding not in modes:
        raise ValueError('decimalMath requires scale 0–28 and half-even, half-up or truncate')
    left, right = _decimal_operand(value), _decimal_operand(other)
    with localcontext() as context:
        # Keep all bounded input digits, including the exponent gap, until final rounding.
        context.prec = 4096
        if operation == 'add': result = left + right
        elif operation == 'subtract': result = left - right
        elif operation == 'multiply': result = left * right
        else:
            if right.is_zero(): raise ValueError('decimalMath cannot divide by zero')
            result = left / right
        rounded = result.quantize(Decimal(1).scaleb(-scale), rounding=modes[rounding])
        return format(rounded if rounded else abs(rounded), 'f')


def _pattern_function(key, text, args):
    try: import regex
    except ImportError as error: raise ValueError('Text pattern functions require the regex package') from error
    if args and args[0] is None:  # a missing pattern matches nothing
        return False if key == 'matches' else text if key == 'replace' else [text]
    pattern = _text(args[0]) if args else ('' if key == 'matches' else ',')
    if len(pattern) > 8192: raise MappingExecutionLimit('Mapping pattern exceeds 8192 characters')
    try:
        if key == 'matches':
            return bool(regex.search(pattern, text, timeout=.1))
        if key == 'replace':
            if len(args) < 2: return text
            replacement = _text(args[1])
            remaining = 16 * 1024 * 1024
            def expand(match):
                nonlocal remaining
                part = match.expand(replacement)
                remaining -= len(part)
                if remaining < 0: raise MappingExecutionLimit('Replacement exceeds 16 Mi characters')
                return part
            return regex.sub(pattern, expand, text, timeout=.5)
        parts = []
        for part in regex.splititer(pattern, text, timeout=.5):
            if len(parts) >= 1_000_000: raise MappingExecutionLimit('Tokenization exceeds 1000000 parts')
            parts.append(part)
        return parts
    except TimeoutError as error:
        raise MappingExecutionLimit(f'{key} pattern evaluation timed out') from error
    except (regex.error, IndexError, RecursionError) as error:
        raise ValueError(f'Invalid {key} pattern or replacement') from error


class LookupIndex(dict):
    """Job-local table snapshot with a lazily built reverse index for scalar translations."""
    def matching_keys(self, value):
        if isinstance(value, (dict, list)):
            return [k for k, v in self.items() if v == value]
        if not hasattr(self, '_reverse'):
            index = {}
            for key, entry in self.items():
                if not isinstance(entry, (dict, list)):
                    index.setdefault((type(entry), entry), []).append(key)
            self._reverse = index
        return self._reverse.get((type(value), value), ())


def _argument_kind(value) -> str:
    if value is None: return 'null'
    if isinstance(value, bool): return 'boolean'
    if isinstance(value, (int, float, Decimal)): return 'number'
    if isinstance(value, str): return 'text'
    if isinstance(value, dict): return 'object'
    if isinstance(value, (list, tuple)): return 'array'
    return type(value).__name__


def apply_function(name: str, value: Any = None, args: list[Any] | None = None, *, lookup_tables=None):
    """Execute the built-in integration-mapper function catalog.

    Wrong argument counts or types raise a ValueError that names the function,
    never a bare Python TypeError/IndexError/KeyError."""
    try:
        return _apply_function(name, value, args, lookup_tables=lookup_tables)
    except ValueError as error:
        text = str(error)
        if not text.startswith(('could not convert string to float', 'invalid literal for int()')): raise
        shown = text.partition(': ')[2][:64]
        raise ValueError(f'{name}: expected a number, received text {shown}') from error
    except RecursionError as error:
        # Deeply nested data (jsonParse of [[[[...]]]]) must fail as a clear limit, not crash the job.
        raise MappingExecutionLimit(f'{name}: the value is nested too deeply to process') from error
    except ArithmeticError as error:
        if isinstance(error, ZeroDivisionError): raise
        # math/decimal overflow and invalid-operation errors carry no useful message of their own.
        raise ValueError(f'{name}: the result is outside the supported numeric range') from error
    except (TypeError, IndexError, KeyError) as error:
        message = str(error)
        if isinstance(error, IndexError) or 'required positional argument' in message:
            detail = 'a required argument is missing. Check the function signature.'
        elif isinstance(error, KeyError) and isinstance(value, dict) and str(name).lower() in ('first', 'last'):
            detail = 'expected an array, received object'
        elif re.match(r"(float|int)\(\) argument", message) and 'NoneType' in message:
            detail = 'expected a number, but a source value is missing or null'
        elif re.match(r"(float|int)\(\) argument|could not convert|unsupported operand|'[<>=]+' not supported", message):
            kinds = ', '.join(dict.fromkeys(_argument_kind(item) for item in [value, *(args or [])]))
            detail = f'cannot use {kinds} here; expected comparable numbers or text'
        elif re.search(r'takes .*positional arguments? but', message):
            detail = 'too many arguments. Check the function signature.'
        elif re.search(r'must be str|expected str|has no attribute|not iterable|unhashable|not subscriptable', message):
            kinds = ', '.join(dict.fromkeys(_argument_kind(item) for item in (args or [value])))
            detail = f'cannot use {kinds} as an argument here. Check the function signature.'
        else:
            detail = message
        raise ValueError(f'{name}: {detail}') from error


def _sequence(value):
    """XPath sequence view of a value: null is empty, and a single XML occurrence (an object or one
    text) is a one-item sequence. Shape-less XML gives one <Item> as an object, not a one-item array."""
    if value is None: return []
    if isinstance(value, list): return value
    if isinstance(value, tuple): return list(value)
    return [value]


# Functions whose first argument is a record or value sequence (and, for the pairs, the second too).
_SEQUENCE_FIRST = frozenset({
    'partitionrequired', 'filterby', 'partitionby', 'sortby', 'pluck', 'indexby', 'sumby', 'orderby', 'zip',
    'minby', 'maxby', 'averageby', 'countby', 'chunks', 'joinby', 'group', 'groupby', 'top', 'distinctvalues',
    'flatten', 'join', 'sort', 'subsequence', 'joinrecords', 'deduplicaterecords', 'reconcilerecords',
    'aggregaterecords', 'pivotrecords', 'unpivotrecords', 'nestrecords', 'validaterecords'})
_SEQUENCE_PAIR = frozenset({'zip', 'joinby', 'joinrecords', 'reconcilerecords'})


def _apply_function(name: str, value: Any = None, args: list[Any] | None = None, *, lookup_tables=None):
    args = list(args or []); key = str(name or '').lower().replace('-', '').replace('_', '')
    if key in _SEQUENCE_FIRST:
        value = _sequence(value)
        if key in _SEQUENCE_PAIR and args: args[0] = _sequence(args[0])
    if key == 'partitionrequired': return _partition_required(value, args)
    if key == 'decimalmath': return _decimal_math(value, args)
    if key in ('regexextract', 'regexextractall', 'titlecase', 'camelcase', 'snakecase', 'kebabcase', 'splittrim',
               'stripaccents', 'truncate', 'converttimezone', 'toepoch', 'fromepoch', 'addbusinessdays',
               'businessdaysbetween', 'isoweek', 'dayofweek', 'lastdayofmonth', 'isdate', 'rounddecimal',
               'formatnumber', 'parsenumber', 'switchcase', 'nullif', 'isblank', 'orderby', 'zip', 'minby',
               'maxby', 'averageby', 'countby', 'hmac'):
        # Engine-bundled extension library; linked into exports with mapper.py.
        from .mapper_library import call
        return call(key, value, args)
    if key in ('jsonpointer', 'jsonpatch', 'jsonmergepatch', 'jsondiff', 'joinrecords', 'deduplicaterecords',
               'redactkeys', 'masktext', 'reconcilerecords', 'aggregaterecords', 'pivotrecords', 'unpivotrecords'):
        from .mapping_documents import FUNCTIONS
        return FUNCTIONS[key](value, *args)
    if key in ('nestrecords', 'flattenobject', 'unflattenobject', 'validaterecords'):
        # Record shaping for integrations; linked into exports with mapper.py.
        from .mapping_shapes import FUNCTIONS as SHAPES
        return SHAPES[key](value, *args)
    if key in ('filterby', 'partitionby', 'sortby', 'pluck'):
        return _select_records(key, value, args)
    if key in ('indexby', 'sumby'):
        if not isinstance(value, list) or not args or not isinstance(args[0], str) or not args[0].strip():
            raise ValueError(f'{name} requires an array and a nonempty field path')
        path = args[0]
        if key == 'indexby':
            mode = args[1] if len(args) > 1 else 'error'
            if mode not in ('first', 'last', 'error') or len(args) > 2:
                raise ValueError('indexBy duplicate policy must be error, first or last')
            result = {}
            for position, row in enumerate(value, 1):
                field = get_path(row, path)
                if type(field) not in (int, str) or not str(field).strip():
                    raise ValueError(f'indexBy record {position}: {path} must be a string or integer key')
                token = str(field)
                if token in result:
                    if mode == 'error':
                        raise ValueError(f'indexBy record {position}: duplicate key at {path}')
                    if mode == 'first':
                        continue
                result[token] = row
            return result
        if len(args) != 1:
            raise ValueError('sumBy requires exactly one field path')
        whole, fractional = 0, Decimal(0)
        has_decimal = exact = False
        with localcontext() as context:
            context.prec = 4096
            for position, row in enumerate(value, 1):
                if not isinstance(row, dict):
                    raise ValueError(f'sumBy record {position}: expected an object')
                field = get_path(row, path)
                if field is None:
                    continue
                if isinstance(field, Decimal) and field.is_finite():
                    # Exact amounts (JSON bodies, NUMERIC columns) stay exact.
                    has_decimal = exact = True
                    fractional += field
                    continue
                if type(field) not in (int, float) or type(field) is float and not math.isfinite(field):
                    raise ValueError(f'sumBy record {position}: {path} must be a finite number')
                if type(field) is int:
                    whole += field
                else:
                    has_decimal = True
                    fractional += Decimal(str(field))
            if not has_decimal:
                return _bounded_integer(whole)
            if exact:
                return _exact_number(Decimal(whole) + fractional)
            total = float(Decimal(whole) + fractional)
        if not math.isfinite(total):
            raise ValueError('sumBy total exceeds the numeric range')
        return total
    if key == 'lookupkey':
        if not args or any(not isinstance(part, (str, int, float, bool)) for part in [value, *args]):
            raise ValueError('lookupKey requires at least two non-null scalar parts')
        return json.dumps([str(part) if not isinstance(part, bool) else str(part).lower() for part in [value, *args]],
                          ensure_ascii=False, separators=(',', ':'))
    if key == 'lookupif':
        if len(args) not in (2, 3) or not isinstance(args[1], bool):
            raise ValueError('lookupIf expects a table name, boolean condition and optional fallback')
        if not args[1]:
            return args[2] if len(args) > 2 else None
        key, args = 'lookuptable', [args[0], *args[2:]]
    if key in ('lookuptable', 'requirelookup', 'reverselookup') and args and isinstance(args[0], str):
        table_name = args[0]
        if table_name not in (lookup_tables or {}):
            raise ValueError(f'Lookup table {table_name!r} was not found')
        args[0] = lookup_tables[table_name]
        if not isinstance(args[0], dict):
            raise ValueError(f'Lookup table {table_name!r} must be an object')
        if key == 'requirelookup' and _lookup_text(value, args[0]) not in args[0]:
            raise ValueError(f'Value is missing from the required lookup table {table_name!r}.')
    if key == 'reverselookup':
        if not args or not isinstance(args[0], dict):
            raise ValueError('reverseLookup requires a table')
        matches = (args[0].matching_keys(value) if isinstance(args[0], LookupIndex) else
                   [k for k, v in args[0].items() if type(v) is type(value) and v == value])
        if len(matches) > 1:
            raise ValueError('Reverse lookup is ambiguous: multiple keys have this value')
        return matches[0] if matches else args[1] if len(args) > 1 else None
    if key in ('lookup', 'lookuptable'):
        if not args or not isinstance(args[0], dict): raise ValueError('lookup requires a lookup table object')
        return args[0].get(_lookup_text(value, args[0]), args[1] if len(args) > 1 else None)
    if key == 'requirelookup':
        if not args or not isinstance(args[0], dict) or _lookup_text(value, args[0]) not in args[0]:
            raise ValueError('Value is missing from the required lookup table.')
        return args[0][_lookup_text(value, args[0])]
    if key == 'enrich':
        if not isinstance(value, dict) or not args or not isinstance(args[0], dict): raise ValueError('enrich requires two objects')
        return {**value, **args[0]}
    if key == 'chunks':
        size = int(args[0] if args else 100)
        if not isinstance(value, list) or size < 1 or size > 10000: raise ValueError('chunks requires an array and a size between 1 and 10000')
        return [value[index:index + size] for index in range(0, len(value), size)]
    if key == 'joinby':
        if not isinstance(value, list) or len(args) < 3 or not isinstance(args[0], list): raise ValueError('joinBy requires two arrays and their key paths')
        index = {}
        for row in args[0]:
            right_key = get_path(row, str(args[2]))
            if right_key is not None:
                index.setdefault(mapping_group_identity(right_key), []).append(row)
        result = []
        for row in value:
            left_key = get_path(row, str(args[1]))
            if left_key is None: continue
            for match in index.get(mapping_group_identity(left_key), ()):
                if len(result) >= 100000: raise ValueError('joinBy exceeds 100000 result records')
                result.append({**row, **match})
        return result
    if key in ('equal', 'deepequal', 'notequal', 'greaterthan', 'lessthan', 'greaterorequal', 'lessorequal'):
        other = args[0] if args else None
        if key != 'deepequal':
            # Same rule as mapping conditions: numeric text from XML/CSV compares as a number
            # with a number, so greaterThan("10", 9) agrees with the condition "10" > 9.
            value, other = _numeric_operands(value, other, False, False)
            if key in ('equal', 'notequal'):
                value, other = _boolean_operands(value, other, False, False)
        if key in ('equal', 'deepequal'): return mapping_group_identity(value) == mapping_group_identity(other)
        if key == 'notequal': return mapping_group_identity(value) != mapping_group_identity(other)
        if key == 'greaterthan': return value > other
        if key == 'lessthan': return value < other
        if key == 'greaterorequal': return value >= other
        return value <= other
    if key in ('add', 'subtract', 'multiply', 'divide'):
        if len(args) > 1:
            # multiply(qty, price, rate) silently ignored rate. Sums and products fold left;
            # a three-operand subtract or divide is ambiguous, so it is an error.
            if key in ('subtract', 'divide'):
                raise ValueError(f'{name} takes exactly two numbers')
            for operand in args:
                value = _apply_function(key, value, [operand])
            return value
        left, right, exact = _decimal_pair(_arithmetic_operand(value), _arithmetic_operand(args[0] if args else None))
        floats = [item for item in (left, right) if type(item) is float]
        if not exact and floats and all(math.isfinite(item) for item in floats):
            # Amounts are calculated as written (0.1 + 0.2 = 0.3, 19.99 * 3 = 59.97), never in binary.
            with localcontext() as context:
                context.prec = 34
                a, b = (Decimal(repr(item)) if type(item) is float else Decimal(item) for item in (left, right))
                if key == 'divide':
                    if b.is_zero(): raise ZeroDivisionError('division by zero')
                    return _decimal_float(a / b)
                context.prec = 4096
                result = a + b if key == 'add' else a - b if key == 'subtract' else a * b
                if any(type(item) is int and abs(item) >= 2 ** 53 for item in (left, right)):
                    # A float cannot hold every digit of a large identifier or minor-unit amount:
                    # add(9007199254740993, 0.5) is 9007199254740993.5, not 9007199254740994.0.
                    return _exact_number(result)
                return _decimal_float(result)
        if exact:
            # A Decimal operand or a literal no float can hold: calculate exactly.
            with localcontext() as context:
                context.prec = 4096 if key != 'divide' else 34
                if key == 'add': return _exact_number(left + right)
                if key == 'subtract': return _exact_number(left - right)
                if key == 'multiply': return _exact_number(left * right)
                if right.is_zero(): raise ZeroDivisionError('division by zero')
                return _exact_number(left / right)
        if key == 'add': return _bounded_integer(left + right)
        if key == 'subtract': return _bounded_integer(left - right)
        if key == 'multiply': return _bounded_integer(left * right)
        return left / right
    if key in ('decimaladd', 'decimalsubtract'):
        if not args: raise ValueError(f'{name} needs two numbers')
        left, right = _decimal_operand(value), _decimal_operand(args[0])
        with localcontext() as context:
            context.prec = 4096
            return _exact_number(left + right if key == 'decimaladd' else left - right)
    if key in ('group', 'groupby'):
        groups = {}
        for item in value or []:
            group_key = get_path(item, str(args[0])) if args and args[0] else item
            token = mapping_group_identity(group_key)
            groups.setdefault(token, []).append(item)
        return list(groups.values())
    if key == 'top':
        count = int(args[0]) if args else 1
        if count < 0: raise ValueError('top count must be nonnegative')
        return _sorted_values(value, True, 'top')[:count]
    if key == 'distinctvalues':
        unique = {}
        for item in value or []:
            unique.setdefault(mapping_group_identity(item), item)
        return list(unique.values())
    if key == 'indexof':
        if isinstance(value, (list, tuple)) and args:
            wanted = mapping_group_identity(args[0])
            return next((i for i, item in enumerate(value) if mapping_group_identity(item) == wanted), -1)
        try: return value.index(args[0])
        except (ValueError, AttributeError, IndexError): return -1
    if key == 'count':
        if value is None and not args: return 0
        # An object or a text is one item: XML-to-JSON gives a single <line> as an object or text, not a
        # one-item array (as first/last, and fn:count in the XSLT export).
        return len(value) if isinstance(value, (list, tuple, set)) and not args else len(args) + 1
    if key in ('min','max','sum','average','avg'):
        values = value if not args and isinstance(value, (list, tuple, set)) else [value, *args]
        if any(isinstance(item, (list, tuple)) for item in values): values = _nested_leaves(values)
        numeric = _numeric_values(values)
        if key == 'min': return min(numeric, default=None)
        if key == 'max': return max(numeric, default=None)
        if not numeric: return 0
        if all(type(item) is int for item in numeric):
            if key == 'sum': return _bounded_integer(sum(numeric))
            if any(abs(item) >= 2 ** 53 for item in numeric):
                # A float cannot hold the average of large identifiers or amounts in minor units.
                total = _bounded_integer(sum(numeric))
                with localcontext() as context:
                    context.prec = len(str(abs(total))) + 34  # every integer digit plus 34 fraction digits
                    average = Decimal(total) / len(numeric)
                return int(average) if average == average.to_integral_value() else _exact_number(average)
        exact = isinstance(numeric[0], Decimal)
        # Add decimals as written (0.1 + 0.2 = 0.3) and round once, like sumBy.
        with localcontext() as context:
            context.prec = 4096
            total = sum(item if isinstance(item, Decimal) else Decimal(repr(item)) if isinstance(item, float) else Decimal(item)
                        for item in numeric)
            if key == 'sum': return _exact_number(total) if exact else _finite_number(total)
            context.prec = 34
            average = total / len(numeric)
        return _exact_number(average) if exact else _finite_number(average)
    if key == 'flatten': return [item for group in (value or []) for item in (group if isinstance(group, list) else [group])]
    # A single XML occurrence (an object or one text value) is a one-item sequence:
    # first("Ada") is "Ada", not "A", and first({...}) is the object.
    if key in ('first', 'last') and not isinstance(value, (list, tuple)): return value
    if key == 'first': return value[0] if value else None
    if key == 'last': return value[-1] if value else None
    if key == 'reverse' and isinstance(value, (list, tuple)): return list(reversed(value))
    if key == 'sort': return _sorted_values(value, bool(args and str(args[0]).lower() in ('desc','true','1')), 'sort')
    if key == 'subsequence': return list(value or [])[int(args[0] if args else 0):int(args[1]) if len(args) > 1 else None]
    if key == 'jsonrender':
        try: from .json_exact import dumps_exact as render  # exact Decimal numbers
        except ImportError: render = json.dumps  # standalone validation copy
        return render(value, separators=(',', ':') if args and args[0] is False else None, default=str, allow_nan=False)
    text = _text(value)
    if key == 'concat': return ''.join(_text(item) for item in [value, *args])
    if key in ('uppercase','upper'): return text.upper()
    if key in ('lowercase','lower'): return text.lower()
    # As in XPath, only space, tab and line ends: other Unicode spaces are part of the text.
    if key == 'trim': return text.strip(' \t\r\n')
    if key == 'normalizespace': return re.sub('[ \t\r\n]+', ' ', text).strip(' ')
    if key == 'normalizephone':
        digits = re.sub(r'[^0-9]', '', text)
        if not digits: raise ValueError('Phone number has no digits.')
        prefix = str(args[0]) if args else ''
        return ('+' if text.lstrip().startswith('+') else prefix if len(digits) == 10 else '') + digits
    if key == 'normalizelanguagetag':
        parts = text.strip().split('-')
        if not re.fullmatch(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*', text.strip()):
            raise ValueError('Invalid language tag.')
        parts = [part.lower() for part in parts]
        for index in range(1, len(parts)):
            part = parts[index]
            if len(part) == 1:
                break  # Extension and private-use subtags stay lowercase.
            if part.isalpha() and len(part) == 4:
                parts[index] = part.title()
            elif part.isalpha() and len(part) == 2:
                parts[index] = part.upper()
        return '-'.join(parts)
    if key == 'stringlength': return len(text)
    if key == 'substring':
        # XPath fn:substring: characters at positions p with round(start) <= p < round(start) + round(length).
        # A start of 0 or less still counts toward the length: substring("hello", 0, 3) is "he".
        first = _position_number(args[0], 'start') if args else 1
        if len(args) > 1:
            end = first + _position_number(args[1], 'length')
            return text[max(first, 1) - 1:max(end, 1) - 1]
        return text[max(first, 1) - 1:]
    if key in ('substringbefore', 'substringafter'):
        if not args: return ''
        delimiter = _text(args[0])
        if not delimiter: return text if key == 'substringafter' else ''
        before, found, after = text.partition(delimiter)
        return (before if key == 'substringbefore' else after) if found else ''
    if key in ('replace','matches','tokenize','split'): return _pattern_function(key, text, args)
    if key == 'join': return _text(args[0] if args else ',').join(map(_text, value or []))
    # Arguments use the same text form as the value: null is "", true is "true" (never "None"/"True").
    if key == 'startswith': return text.startswith(_text(args[0] if args else ''))
    if key == 'endswith': return text.endswith(_text(args[0] if args else ''))
    if key == 'contains': return _text(args[0] if args else '') in text
    if key == 'compare': return (text > _text(args[0])) - (text < _text(args[0])) if args else 0
    if key == 'translate':
        if len(args) < 2: return text
        table, replacements = {}, _text(args[1])
        for index, char in enumerate(_text(args[0])):
            table.setdefault(ord(char), replacements[index] if index < len(replacements) else None)
        return text.translate(table)
    if key in ('padleft','padright'):
        width = int(args[0])
        if width > 16 * 1024 * 1024: raise MappingExecutionLimit('Padding exceeds 16 Mi characters')
        fill = _text(args[1]) if len(args) > 1 and args[1] is not None else ' '
        if not fill: raise ValueError(f'{name} needs a fill character, for example " " or "0"')
        return (text.rjust if key == 'padleft' else text.ljust)(width, fill[:1])
    if key == 'capitalize': return text.capitalize()
    if key == 'prefix': return _text(args[0] if args else '') + text
    if key == 'suffix': return text + _text(args[0] if args else '')
    if key in ('string','tostring'): return text
    if key in ('number','decimal'):
        if isinstance(value, Decimal): return _exact_number(value)
        if isinstance(value, str) and _NUMERIC_TEXT.fullmatch(value.strip()):
            number_text = value.strip()
            if re.fullmatch(r'[+-]?\d{1,4096}', number_text): return int(number_text)  # "100" -> 100
            return _exact_json_float(number_text)  # keeps digits a float would round
        return _finite_number(value)
    if key in ('integer','tointeger'): return _integer_value(value)
    if key == 'boolean':
        if _is_number(value): return value == 1  # 1, 1.0 and an exact 1.00 alike
        return value if isinstance(value, bool) else str(value).strip().lower() in ('true','1','yes','on')
    if key == 'strictboolean': return _coerce(value, 'boolean', 'safe')
    if key == 'nonnegativeinteger':
        result = _coerce(value, 'integer', 'safe')
        if result is None or result < 0: raise ValueError('Expected a nonnegative whole number.')
        return result
    if key == 'round':
        places = int(args[0]) if args else 0
        operand = _rounded_operand(value)
        if (type(operand) is float and math.isfinite(operand) or isinstance(operand, Decimal)) and abs(places) <= 400:
            # XPath fn:round on the value as written: 2.675 -> 2.68, 2.5 -> 3, -2.5 -> -2.
            exact = operand if isinstance(operand, Decimal) else Decimal(repr(operand))
            if exact and exact.adjusted() + places >= 4000: return _round_number(operand, places)
            with localcontext() as context:
                context.prec = 4096
                rounded = exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP if exact >= 0 else ROUND_HALF_DOWN)
            return _exact_number(rounded) if isinstance(operand, Decimal) else _decimal_float(rounded)
        return _round_number(operand, places)
    if key == 'roundhalftoeven':
        places = int(args[0]) if args else 0
        operand = _rounded_operand(value)
        if type(operand) is int:
            return _round_number(operand, places)
        if isinstance(operand, Decimal):
            with localcontext() as context:
                context.prec = 4096
                return _exact_number(operand.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN))
        return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN))
    if key == 'floor': return math.floor(_arithmetic_operand(value))
    if key in ('ceiling','ceil'): return math.ceil(_arithmetic_operand(value))
    if key == 'abs': return abs(_rounded_operand(value))
    if key == 'sqrt': return math.sqrt(float(value))
    if key == 'power': return math.pow(float(value), float(args[0]))
    if key in ('modulo','mod'):
        left, right, exact = _decimal_pair(_arithmetic_operand(value), _arithmetic_operand(args[0] if args else None))
        floats = [item for item in (left, right) if type(item) is float]
        if not exact and floats and all(math.isfinite(item) for item in floats):
            # 0.3 mod 0.1 is 0 as written, not the binary remainder 0.09999999999999998.
            if not right: raise ZeroDivisionError('modulo by zero')
            left, right = (Decimal(repr(item)) if type(item) is float else Decimal(item) for item in (left, right))
            with localcontext() as context:
                context.prec = 4096
                remainder = left % right
                if remainder and (remainder < 0) != (right < 0): remainder += right
                return _decimal_float(remainder)
        if not exact: return left % right
        if right.is_zero(): raise ZeroDivisionError('modulo by zero')
        with localcontext() as context:
            context.prec = 4096
            remainder = left % right  # Decimal keeps the dividend's sign; match float/int floor semantics
            if remainder and (remainder < 0) != (right < 0): remainder += right
            return _exact_number(remainder)
    if key == 'clamp':
        if len(args) < 2: raise ValueError('clamp needs a value, a minimum and a maximum')
        low, high, number = (_arithmetic_operand(item) for item in (args[0], args[1], value))
        result = max(low, min(high, number))
        # Float as before, unless a float would round the value (large integers, exact decimals).
        if isinstance(result, Decimal): return _exact_number(result)
        return float(result) if type(result) is float or abs(result) < 2 ** 53 else result
    now = datetime.now(timezone.utc)
    if key == 'currentdate': return now.date().isoformat()
    if key == 'currenttime': return now.time().isoformat(timespec='seconds')
    if key in ('currentdatetime','now'): return now.isoformat()
    if key in ('parsedate','parsedatetime'):
        if args and args[0] not in (None, ''):
            from .mapper_library import parse_date_pattern
            return parse_date_pattern(value, str(args[0]), args[1] if len(args) > 1 else None).isoformat()
        return _date_value(value).isoformat()
    if key == 'toutc': return _date_value(value).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    if key in ('formatdate','formatdatetime'):
        pattern = str(args[0] if args else 'yyyy-MM-dd')
        if '%' in pattern and len(args) < 2:
            return _date_value(value).strftime(_date_pattern(pattern))  # legacy strftime patterns
        from .mapper_library import format_date_pattern
        return format_date_pattern(value, pattern, args[1] if len(args) > 1 else None)
    if key in ('adddays','addhours','addminutes','addseconds'):
        amount = float(args[0] if args else 0); unit = {'adddays':'days','addhours':'hours','addminutes':'minutes','addseconds':'seconds'}[key]
        return (_date_value(value) + timedelta(**{unit: amount})).isoformat()
    if key == 'addmonths':
        parsed = _date_value(value); total = parsed.year * 12 + parsed.month - 1 + int(args[0] if args else 0); year, month = divmod(total, 12)
        return parsed.replace(year=year, month=month + 1, day=min(parsed.day, calendar.monthrange(year, month + 1)[1])).isoformat()
    if key == 'datedifference': return (_date_value(args[0]) - _date_value(value)).total_seconds() / 86400 if args else 0
    if key in ('year','month','day','hour','minute','second'): return getattr(_date_value(value), key)
    if key == 'timezonefromdatetime': return _date_value(value).strftime('%z')
    if key == 'not': return not bool(value)
    if key in ('exists','isnotempty'): return value not in (None, '', [], {})
    if key in ('empty','isempty'): return value in (None, '', [], {})
    if key in ('default','coalesce'):
        return next((item for item in [value, *args] if item not in (None, '')), None)
    if key == 'ifthenelse': return args[0] if bool(value) and args else (args[1] if len(args) > 1 else None)
    if key == 'reverse': return text[::-1]
    if key == 'jsonparse': return json.loads(text, parse_float=_exact_json_float, parse_constant=_finite_number)
    if key in ('renderxml', 'xmlrender'): return _render_xml(value, str(args[0]) if args and args[0] not in (None, '') else 'root', bool(args[1]) if len(args) > 1 else False)
    if key == 'base64encode': return base64.b64encode(_utf8(text)).decode()
    if key == 'base64decode':
        try: return base64.b64decode(re.sub(r'[ \t\r\n]', '', text), validate=True).decode()
        except ValueError as error: raise ValueError('Expected valid Base64 containing UTF-8 text') from error
    if key == 'hexencode': return _utf8(text).hex()
    if key == 'hexdecode':
        try: return bytes.fromhex(text).decode()
        except ValueError as error: raise ValueError('Expected hexadecimal digits encoding UTF-8 text') from error
    if key == 'urlencode': return urllib.parse.quote(_utf8(text), safe='')
    if key == 'urldecode':
        from .text_safety import percent_decoded
        return percent_decoded(text)
    if key == 'uuid': return str(uuid.uuid4())
    if key == 'hash':
        algorithm = str(args[0] if args and args[0] is not None else 'sha256').replace('-', '').lower()
        if algorithm not in ('md5', 'sha1', 'sha224', 'sha256', 'sha384', 'sha512', 'sha3_256', 'sha3_512', 'blake2b', 'blake2s'):
            raise ValueError(f'Unsupported hash algorithm {algorithm!r}. Use md5, sha1, sha224, sha256, sha384, sha512, '
                             'sha3_256, sha3_512, blake2b or blake2s.')
        return hashlib.new(algorithm, _utf8(text)).hexdigest()
    raise ValueError(f'Unsupported mapper function {name!r}')


def _finite_number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('The mapping produced a non-finite number. JSON requires a finite number.')
    return result


def _exact_json_float(token):
    # jsonParse keeps decimals that a float would round (12345678901234567.89).
    number = _finite_number(token)
    exact = Decimal(token)
    return number if Decimal(repr(number)) == exact else exact


def transform_value(value: Any, functions: list[Any], lookup_tables=None):
    for spec in functions or []:
        name, args = (spec, []) if isinstance(spec, str) else (spec.get('name'), spec.get('args', []))
        value = apply_function(name, value, args, lookup_tables=lookup_tables)
    return value


def _coerce(value: Any, target_type: str, policy: str, check=None):
    if value is None or policy == 'off': return value
    target = str(target_type or '').lower()
    if target.endswith('[]'):
        if not isinstance(value, (list, tuple)):
            if policy == 'strict':
                raise ValueError(f'Expected {target_type}, received {type(value).__name__}')
            value = [value]
        converted = []
        for item in value:
            if check:
                check()
            converted.append(_coerce(item, target[:-2], policy, check))
        return converted
    if target in ('string', 'normalizedstring', 'token', 'date', 'datetime', 'time', 'anyuri'):
        if isinstance(value, str): return value
        if policy == 'strict': raise ValueError(f'Expected {target_type}, received {type(value).__name__}')
        return _text(value)  # true/false, not Python's True/False
    if target in ('integer', 'int', 'long', 'short', 'byte'):
        if isinstance(value, bool): raise ValueError(f'Expected {target_type}, received boolean')
        if isinstance(value, int): return value
        if policy == 'strict': raise ValueError(f'Expected {target_type}, received {type(value).__name__}')
        if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
            raise ValueError(f'Cannot safely coerce {value!r} to {target_type} without losing precision')
        if isinstance(value, str) and _NUMERIC_TEXT.fullmatch(value.strip()) and len(value) <= 4096:
            # Flat files and XML often write whole numbers as "12.0" or "1e3".
            value = Decimal(value.strip())
            if value and value.adjusted() >= 4096:
                raise ValueError(f'Cannot coerce a number of more than 4096 digits to {target_type}')
        if isinstance(value, Decimal) and (not value.is_finite() or value != value.to_integral_value()):
            raise ValueError(f'Cannot safely coerce {value} to {target_type} without losing precision')
        if isinstance(value, str) and not value.strip():
            raise ValueError(f'Cannot coerce empty text to {target_type}. '
                             'Use default(value, 0) or nullIf(value, "") for blank source values.')
        try: return int(value)
        except (TypeError, ValueError):
            raise ValueError(f'Cannot coerce {str(value)[:64]!r} to {target_type}') from None
    if target in ('number', 'decimal', 'double', 'float'):
        if isinstance(value, bool): raise ValueError(f'Expected {target_type}, received boolean')
        if isinstance(value, (int, float)): return value
        if isinstance(value, Decimal): return _exact_number(value)  # exact decimals stay exact
        if policy == 'strict': raise ValueError(f'Expected {target_type}, received {type(value).__name__}')
        if isinstance(value, str) and _NUMERIC_TEXT.fullmatch(value.strip()):
            text = value.strip()
            if re.fullmatch(r'[+-]?\d{1,4096}', text): return int(text)  # "100" -> 100
            return _exact_json_float(text)
        if isinstance(value, str):
            # Never Python's "could not convert string to float"; empty CSV/XML cells are the usual cause.
            if not value.strip():
                raise ValueError(f'Cannot coerce empty text to {target_type}. '
                                 'Use default(value, 0) or nullIf(value, "") for blank source values.')
            raise ValueError(f'Cannot coerce {value[:64]!r} to {target_type}: expected numeric text such as 12 or 12.50')
        return _finite_number(value)
    if target in ('boolean', 'bool'):
        if isinstance(value, bool): return value
        if policy == 'strict': raise ValueError(f'Expected {target_type}, received {type(value).__name__}')
        if _is_number(value) and value in (0, 1): return value == 1  # also 1.0 of a JSON document or 1.00 of a database
        text = str(value).strip().lower()
        if text not in ('true', 'false', '1', '0', 'yes', 'no', 'on', 'off'): raise ValueError(f'Cannot coerce {value!r} to boolean')
        return text in ('true', '1', 'yes', 'on')
    return value


def _clean_empty(value: Any):
    if isinstance(value, dict):
        cleaned = {key: _clean_empty(item) for key, item in value.items()}
        return {key: item for key, item in cleaned.items() if item not in (None, '', [], {})}
    if isinstance(value, list): return [item for item in (_clean_empty(entry) for entry in value) if item not in (None, '', [], {})]
    return value


def has_linked_xsd(schema):
    return isinstance(schema, str) and schema.lstrip().startswith('<') and bool(
        re.search(r'<(?:[\w.-]+:)?(?:import|include|redefine|override)\b', schema))


def validate_xsd_output(document: Any, schema: str, _budget=None, catalog=None) -> list[str]:
    """Validate named/inline XSD structures without requiring optional parents."""
    errors = []
    try: root = ElementTree.fromstring(schema)
    except ElementTree.ParseError: return ['Invalid target XSD']
    local = lambda node: node.tag.rsplit('}', 1)[-1] if isinstance(node.tag, str) else ''
    types = {node.attrib.get('name'): node for node in root if local(node) in ('complexType', 'simpleType')}
    elements = {node.attrib.get('name'): node for node in root if local(node) == 'element'}
    groups = {node.get('name'): node for node in root if local(node) == 'group'}
    particles = ('element', 'choice', 'sequence', 'all', 'group')

    def resolve(node, reference, declarations, *kinds):
        if catalog is not None:
            return catalog.lookup(node, reference, *kinds)
        return declarations.get(reference.split(':')[-1])

    def children(node, seen=()):
        ref = node.get('ref', '') if local(node) == 'group' else ''
        if not ref:
            return [child for child in node if local(child) in particles]
        group = resolve(node, ref, groups, 'group')
        if group is None or group in seen:
            return []
        return children(group, (*seen, group))

    def populated(value, name):
        return name in value and value[name] != []

    def property_name(node, keys):
        name = node.get('name') or node.get('ref', '').split(':')[-1]
        return keys.get(node, ('@' if local(node) == 'attribute' else '') + name)

    def names(node, keys, depth=0):
        if _budget: _budget()
        if depth >= 64: raise ValueError('XSD model group nesting exceeds 64 levels')
        if local(node) == 'element':
            return {property_name(node, keys)}
        return set().union(*(names(child, keys, depth + 1) for child in children(node)))

    def can_be_empty(node):
        if node.get('minOccurs') == '0':
            return True
        if local(node) == 'element':
            return False
        checks = map(can_be_empty, children(node))
        return any(checks) if local(node) == 'choice' else all(checks)

    def unit_alternatives(node):
        if node.get('minOccurs', '1') != '1' or node.get('maxOccurs', '1') != '1':
            return []
        if local(node) == 'element':
            return [node]
        if local(node) in particles:
            branches = [unit_alternatives(child) for child in children(node)]
            if branches and (local(node) == 'choice' or len(branches) == 1) and all(branches):
                return [element for branch in branches for element in branch]
        return []

    def scalar(value, name):
        name = name.split(':')[-1].lower()
        if name in ('string', 'normalizedstring', 'token', 'date', 'datetime', 'time', 'anyuri', 'hexbinary', 'base64binary'): return isinstance(value, str)
        if name in ('integer', 'int', 'long', 'short', 'byte', 'nonnegativeinteger', 'positiveinteger'): return isinstance(value, int) and not isinstance(value, bool)
        if name in ('number', 'decimal', 'double', 'float'): return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
        if name in ('boolean', 'bool'): return isinstance(value, bool)
        return True

    def contents(container, value, path, active, keys):
        for child in container:
            tag = local(child)
            if tag in ('element', 'attribute'): field(child, value, path, active, keys)
            elif tag in particles: particle(child, value, path, active, keys)
            elif tag == 'extension':
                base = resolve(child, child.get('base', ''), types, 'complexType', 'simpleType')
                if base is not None and base not in active: contents(base, value, path, (*active, base), keys)
                contents(child, value, path, active, keys)
            elif tag in ('complexContent', 'simpleContent'): contents(child, value, path, active, keys)

    def particle(node, value, path, active, keys, depth=0):
        if _budget: _budget()
        if depth >= 64: raise ValueError('XSD model group nesting exceeds 64 levels')
        if local(node) == 'element':
            field(node, value, path, active, keys)
            return
        branches = children(node)
        if local(node) != 'choice':
            maximum = node.get('maxOccurs', '1')
            leaves = unit_alternatives(branches[0]) if len(branches) == 1 and maximum != '1' else []
            if leaves:
                present = [(leaf, property_name(leaf, keys)) for leaf in leaves if populated(value, property_name(leaf, keys))]
                count = sum(len(value[name]) if isinstance(value[name], list) else 1 for _, name in present)
                minimum = int(node.get('minOccurs', '1'))
                if count < minimum or maximum != 'unbounded' and count > int(maximum):
                    errors.append(f'{path}: model group occurrence count is outside {minimum}..{maximum}')
                for leaf, _ in present:
                    field(leaf, value, path, active, keys, choice_maximum='unbounded')
            elif node.get('minOccurs') != '0' or any(populated(value, name) for name in names(node, keys)):
                for child in branches:
                    particle(child, value, path, active, keys, depth + 1)
            return

        branch_names = [names(branch, keys) for branch in branches]
        present = {name for name in set().union(*branch_names) if populated(value, name)}
        minimum = int(node.get('minOccurs', '1'))
        maximum = node.get('maxOccurs', '1')
        bounds_error = f'{path}: choice occurrence count is outside {minimum}..{maximum}'
        flat = [unit_alternatives(branch) for branch in branches]
        if flat and all(flat):
            alternatives = {next(iter(names(leaf, keys))): leaf for branch in flat for leaf in branch}
            occurrences = sum(len(value[name]) if isinstance(value[name], list) else 1 for name in present)
            if occurrences < minimum or maximum != 'unbounded' and occurrences > int(maximum):
                errors.append(bounds_error)
            for name, leaf in alternatives.items():
                if name in present:
                    field(leaf, value, path, active, keys, choice_maximum='unbounded')
            return
        if not present:
            if minimum and not any(can_be_empty(branch) for branch in branches):
                errors.append(bounds_error)
            return
        if maximum == '0':
            errors.append(bounds_error)
            return

        # Validate a selected composite branch independently. Overlapping
        # field names can occur in alternatives, so try each possible branch.
        failures = []
        for branch, branch_keys in zip(branches, branch_names):
            if not present <= branch_keys:
                continue
            start = len(errors)
            particle(branch, value, path, active, keys, depth + 1)
            if len(errors) == start:
                if minimum > 1 and not any(can_be_empty(option) for option in branches):
                    errors.append(bounds_error)
                return
            failures.append(errors[start:])
            del errors[start:]
        if failures:
            errors.extend(min(failures, key=len))
        else:
            errors.append(bounds_error if all(local(branch) == 'element' for branch in branches)
                          else f'{path}: mapped fields do not match a single XSD choice alternative')

    key_cache = {}
    def field(node, parent, prefix, active=(), keys=None, *, choice_maximum=None):
        if _budget: _budget()
        name = property_name(node, keys or {})
        if not name: return
        path = f'{prefix}.{name}'.strip('.')
        minimum = 1 if node.attrib.get('use') == 'required' else 0 if local(node) == 'attribute' else int(node.attrib.get('minOccurs', '1'))
        maximum = choice_maximum or node.attrib.get('maxOccurs', '1')
        if not isinstance(parent, dict) or name not in parent:
            if minimum: errors.append(f'{path}: required field is not mapped')
            return
        value = parent[name]
        # A scalar or object represents one XSD occurrence, even when more are allowed.
        values = value if isinstance(value, list) else [value]
        if len(values) < minimum or maximum != 'unbounded' and len(values) > int(maximum): errors.append(f'{path}: occurrence count is outside {minimum}..{maximum}')
        declaration = resolve(node, node.get('ref', ''), elements, local(node))
        if declaration is None: declaration = node
        type_ref = declaration.get('type', 'string')
        type_name = type_ref.split(':')[-1]
        definition = next((child for child in declaration if local(child) in ('complexType', 'simpleType')), None)
        if definition is None: definition = resolve(declaration, type_ref, types, 'complexType', 'simpleType')
        for index, item in enumerate(values):
            item_path = f'{path}[{index + 1}]' if isinstance(value, list) else path
            if item is None and declaration.get('nillable') in ('true', '1'):
                continue
            if definition is not None and local(definition) == 'complexType':
                if not isinstance(item, dict): errors.append(f'{item_path}: expected object'); continue
                if catalog is not None and definition not in key_cache:
                    key_cache[definition] = catalog.sibling_keys(catalog.members(definition, budget=[16000]))
                contents(definition, item, item_path, (*active, definition), key_cache.get(definition, {}))
            else:
                restriction = next((child for child in definition.iter() if local(child) == 'restriction'), None) if definition is not None else None
                expected = restriction.attrib.get('base', type_name) if restriction is not None else type_name
                if not scalar(item, expected): errors.append(f'{item_path}: expected {expected.split(":")[-1]}')
                if restriction is not None:
                    lexical = str(item).lower() if isinstance(item, bool) else str(item)
                    facets = {}
                    for facet in restriction: facets.setdefault(local(facet), []).append(facet.attrib.get('value', ''))
                    if 'enumeration' in facets and lexical not in facets['enumeration']: errors.append(f'{item_path}: value is not in enumeration')
                    for facet in ('length', 'minLength', 'maxLength'):
                        if facet in facets:
                            bound = int(facets[facet][0]); length = len(lexical)
                            if (facet == 'length' and length != bound or facet == 'minLength' and length < bound or facet == 'maxLength' and length > bound): errors.append(f'{item_path}: violates {facet}')
                    for pattern in facets.get('pattern', []):
                        if not pattern_matches(pattern, lexical, full=True): errors.append(f'{item_path}: does not match XSD pattern')
                    numeric_facets = {'minInclusive', 'maxInclusive', 'minExclusive', 'maxExclusive', 'fractionDigits', 'totalDigits'}
                    if not isinstance(item, bool) and isinstance(item, (int, float)) and numeric_facets.intersection(facets):
                        numeric = Decimal(str(item))
                        if not numeric.is_finite():
                            errors.append(f'{item_path}: numeric restrictions require a finite value')
                            continue
                        for facet in ('minInclusive', 'maxInclusive', 'minExclusive', 'maxExclusive'):
                            if facet in facets:
                                bound = Decimal(facets[facet][0])
                                if {'minInclusive': numeric < bound, 'maxInclusive': numeric > bound, 'minExclusive': numeric <= bound, 'maxExclusive': numeric >= bound}[facet]: errors.append(f'{item_path}: violates {facet}')
                        if 'fractionDigits' in facets or 'totalDigits' in facets:
                            with localcontext(prec=len(numeric.as_tuple().digits)):
                                digits = numeric.normalize().as_tuple()
                            if 'fractionDigits' in facets and max(0, -digits.exponent) > int(facets['fractionDigits'][0]): errors.append(f'{item_path}: violates fractionDigits')
                            if 'totalDigits' in facets and len(digits.digits) + max(0, digits.exponent) > int(facets['totalDigits'][0]): errors.append(f'{item_path}: violates totalDigits')

    selected=root.get('{urn:mina:schema-selection}element')
    if catalog is not None:
        top = next(iter(catalog.roots), None)
        if top is None:
            return ['The target XSD has no available root element']
    else:
        top = next((node for node in root if local(node) == 'element' and (not selected or node.get('name')==selected.rsplit('}',1)[-1])), None)
    if top is not None: field(top, document, '')
    return errors


def contains_mapping_key(document, matches, budget=None):
    pending = [document]
    while pending:
        if budget: budget()
        value = pending.pop()
        if isinstance(value, dict):
            if any(matches(key) for key in value if isinstance(key, str)):
                return True
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return False


def validate_output(document: Any, schema: Any, _budget=None, *, xsd_options=None) -> list[str]:
    """Validate project JSON contracts, including local refs and value constraints.

    This dependency-free subset does not fetch remote references or infer formats.
    """
    started = clock.monotonic()
    def budget():
        if _budget: _budget()
        if clock.monotonic() - started > 30: raise ValueError('Contract validation deadline exceeded')
    if isinstance(schema, str) and schema.strip():
        try: schema = json.loads(schema)
        except (ValueError, TypeError):
            catalog = None
            options = xsd_options or {}
            bundle = (options.get('xmlTargetSchemaPath', ''), tuple((options.get('xmlSchemaDocuments') or {}).items()))
            from .xml_names import XML_ORDER, has_repeating_xml_compositor

            if has_repeating_xml_compositor(schema) or has_linked_xsd(schema):
                ordered_xml = contains_mapping_key(document, lambda key: key == XML_ORDER, budget)
            else:
                ordered_xml = False
            if ordered_xml:
                from lxml import etree
                from .data_formats import DataFormats, element_place, render_xsd_value, xsd_shape
                from .faults import MinaFault
                from .input_report import InputErrors

                try:
                    shape = xsd_shape(schema, bundle=bundle)
                    name = shape['xml']['name']
                    if not isinstance(document, dict) or name not in document:
                        return [f'{name}: required field is not mapped']
                    xml = render_xsd_value(shape, document[name], nil_for_null=True)
                    DataFormats.validate_xml_document(xml, schema, bundle, complete=True, place=element_place)
                    return []
                except InputErrors as error:
                    return error.errors
                except (MinaFault, ValueError, TypeError, etree.Error) as error:
                    return [str(error)]
            if (xsd_options is not None and has_linked_xsd(schema)) or (re.search(r'\bform\s*=', schema) and
                    contains_mapping_key(document, lambda key: key.removeprefix('@').startswith('Q~'), budget)):
                from .data_formats import mapping_xsd_catalog

                catalog = mapping_xsd_catalog(schema, bundle)
            return validate_xsd_output(document, schema, budget, catalog)
    if schema is None or schema == '': return []
    if isinstance(schema, dict) and schema and not any(key in schema for key in
            ('type', 'properties', '$ref', '$defs', 'definitions', 'enum', 'const', 'allOf', 'anyOf', 'oneOf', 'not',
             'items', 'prefixItems', 'required', 'pattern', 'format', 'patternProperties', 'if', 'dependentRequired',
             'dependentSchemas', 'dependencies', 'contains', 'additionalProperties', 'propertyNames', 'minProperties',
             'maxProperties', 'minItems', 'maxItems', 'uniqueItems', 'minLength', 'maxLength', 'minimum', 'maximum',
             'exclusiveMinimum', 'exclusiveMaximum', 'multipleOf')):
        return [f'{field["path"]}: required field is not mapped' for field in flatten_schema(schema)
                if field.get('required') and get_path(document, field['path']) is None]
    fingerprint = mapping_group_identity
    def matches(value, expected):
        if expected == 'null': return value is None
        if expected == 'object': return isinstance(value, dict)
        if expected == 'array': return isinstance(value, list)
        if expected == 'string': return isinstance(value, str)
        if expected in ('integer', 'int'): return not isinstance(value, bool) and isinstance(value, (int, float)) and (not isinstance(value, float) or math.isfinite(value)) and int(value) == value
        if expected in ('number', 'decimal', 'double', 'float'): return not isinstance(value, bool) and isinstance(value, (int, float, Decimal)) and (not isinstance(value, (float, Decimal)) or math.isfinite(value))
        if expected in ('boolean', 'bool'): return isinstance(value, bool)
        return True
    def walk(value, definition, path='', depth=0):
        budget()
        label = path or 'result'
        errors = []
        if depth > 128: return [f'{label}: schema recursion limit exceeded']
        if definition is True: return []
        if definition is False: return [f'{label}: value is prohibited by schema']
        if not isinstance(definition, dict): return [f'{label}: invalid schema definition']
        if '$ref' in definition:
            reference = definition['$ref']
            if not isinstance(reference, str) or not reference.startswith('#'):
                return [f'{label}: only local JSON schema references are supported']
            try:
                resolved = local_schema_target(schema, reference)
            except (KeyError, IndexError, TypeError, ValueError): return [f'{label}: unresolved schema reference {reference}']
            errors.extend(walk(value, resolved, path, depth + 1))
        expected = definition.get('type')
        types = expected if isinstance(expected, list) else [expected] if expected else []
        if types and not any(matches(value, kind) for kind in types): return [*errors, f'{label}: expected {" or ".join(types)}']
        if 'const' in definition and fingerprint(value) != fingerprint(definition['const']): errors.append(f'{label}: value does not match const')
        if 'enum' in definition and not any(fingerprint(value) == fingerprint(item) for item in definition['enum']): errors.append(f'{label}: value is not in enum')
        for keyword in ('allOf', 'anyOf', 'oneOf'):
            if keyword in definition:
                branches = [walk(value, child, path, depth + 1) for child in definition[keyword]]
                passed = sum(not branch for branch in branches)
                if keyword == 'allOf': errors.extend(error for branch in branches for error in branch)
                elif keyword == 'anyOf' and not passed: errors.append(f'{label}: does not match any allowed schema')
                elif keyword == 'oneOf' and passed != 1: errors.append(f'{label}: must match exactly one allowed schema')
        if 'if' in definition:
            branch = 'then' if not walk(value, definition['if'], path, depth + 1) else 'else'
            if branch in definition: errors.extend(walk(value, definition[branch], path, depth + 1))
        if 'not' in definition and not walk(value, definition['not'], path, depth + 1): errors.append(f'{label}: matches a prohibited schema')
        if isinstance(value, dict):
            for required in definition.get('required', []):
                if required not in value: errors.append(f'{path + "." if path else ""}{required}: required field is not mapped')
            properties = definition.get('properties', {})
            patterns = definition.get('patternProperties', {})
            for trigger, dependencies in definition.get('dependentRequired', {}).items():
                if trigger in value:
                    for dependency in dependencies:
                        if dependency not in value: errors.append(f'{label}: {trigger} requires {dependency}')
            for trigger, dependency in definition.get('dependentSchemas', {}).items():
                if trigger in value:
                    errors.extend(walk(value, dependency, path, depth + 1))
            for trigger, dependency in definition.get('dependencies', {}).items():
                if trigger in value:
                    if isinstance(dependency, list):
                        for field in dependency:
                            if field not in value: errors.append(f'{label}: {trigger} requires {field}')
                    else:
                        errors.extend(walk(value, dependency, path, depth + 1))
            for key, item in value.items():
                matched = []
                for pattern, child in patterns.items():
                    budget()
                    if pattern_matches(pattern, key): matched.append(child)
                children = ([properties[key]] if key in properties else []) + matched
                if not children: children = [definition.get('additionalProperties', True)]
                for child in children: errors.extend(walk(item, child, f'{path}.{key}'.strip('.'), depth + 1))
                if 'propertyNames' in definition: errors.extend(walk(key, definition['propertyNames'], f'{label} property {key}', depth + 1))
            for keyword, comparison in (('minProperties', len(value) < definition.get('minProperties', 0)), ('maxProperties', len(value) > definition.get('maxProperties', len(value)))):
                if comparison: errors.append(f'{label}: violates {keyword}')
        elif isinstance(value, list):
            if len(value) < definition.get('minItems', 0): errors.append(f'{label}: fewer than minItems')
            if len(value) > definition.get('maxItems', len(value)): errors.append(f'{label}: more than maxItems')
            if definition.get('uniqueItems') and len({fingerprint(item) for item in value}) != len(value): errors.append(f'{label}: duplicate items are not allowed')
            if 'contains' in definition:
                count = sum(not walk(item, definition['contains'], f'{label}[{index + 1}]', depth + 1) for index, item in enumerate(value))
                if count < definition.get('minContains', 1) or count > definition.get('maxContains', len(value)): errors.append(f'{label}: violates contains count')
            prefix = definition.get('prefixItems', [])
            items = definition.get('items', True)
            if isinstance(items, list): prefix, items = items, definition.get('additionalItems', True)
            for index, item in enumerate(value):
                child = prefix[index] if index < len(prefix) else items
                errors.extend(walk(item, child, f'{label}[{index + 1}]', depth + 1))
        elif isinstance(value, str):
            if 'pattern' in definition and not pattern_matches(definition['pattern'], value): errors.append(f'{label}: does not match pattern')
            if 'format' in definition and not format_valid(value, definition['format']): errors.append(f'{label}: invalid {definition["format"]} format')
            if len(value) < definition.get('minLength', 0): errors.append(f'{label}: shorter than minLength')
            if len(value) > definition.get('maxLength', len(value)): errors.append(f'{label}: longer than maxLength')
        elif not isinstance(value, bool) and isinstance(value, (int, float, Decimal)):
            if isinstance(value, (float, Decimal)) and not math.isfinite(value): errors.append(f'{label}: number must be finite')
            else:
                for inclusive, exclusive, lower in (('minimum', 'exclusiveMinimum', True), ('maximum', 'exclusiveMaximum', False)):
                    if inclusive in definition:
                        bound = definition[inclusive]
                        if not matches(bound, 'number'):
                            errors.append(f'{label}: {inclusive} must be a number')
                        elif (value < bound if lower else value > bound):
                            errors.append(f'{label}: violates {inclusive}')
                    if exclusive not in definition:
                        continue
                    bound = definition.get(exclusive)
                    if isinstance(bound, bool):
                        if inclusive not in definition:
                            errors.append(f'{label}: {exclusive} requires {inclusive} when used as a boolean')
                        elif bound and value == definition[inclusive]:
                            errors.append(f'{label}: violates {exclusive}')
                    elif not matches(bound, 'number'):
                        errors.append(f'{label}: {exclusive} must be a number or a legacy boolean')
                    elif (value <= bound if lower else value >= bound):
                        errors.append(f'{label}: violates {exclusive}')
                if 'multipleOf' in definition:
                    divisor = definition['multipleOf']
                    if not matches(divisor, 'number') or divisor <= 0:
                        errors.append(f'{label}: multipleOf must be a positive number')
                    elif (Fraction(Decimal(str(value))) / Fraction(Decimal(str(divisor)))).denominator != 1:
                        errors.append(f'{label}: violates multipleOf')
        return errors
    return walk(document, schema)


def _clean_path(value: Any) -> str:
    text = str(value or '').strip()
    return text[2:-1] if text.startswith('${') and text.endswith('}') else text


def _relative_path(path: str, parent: str) -> str | None:
    path, parent = _clean_path(path), _clean_path(parent)
    if path == parent: return ''
    if parent and path.startswith(parent + '.'): return path[len(parent) + 1:]
    return None


def _function_arguments(raw: str) -> list[str]:
    arguments: list[str] = []; start = 0; depth = 0; quote = ''; escaped = False
    for index, character in enumerate(raw):
        if quote:
            if escaped: escaped = False
            elif character == '\\': escaped = True
            elif character == quote: quote = ''
        elif character in ('"', "'"): quote = character
        elif character in '([{': depth += 1
        elif character in ')]}': depth = max(0, depth - 1)
        elif character == ',' and depth == 0: arguments.append(raw[start:index].strip()); start = index + 1
    if raw[start:].strip(): arguments.append(raw[start:].strip())
    return arguments


def _function_call(text: str):
    match = re.fullmatch(r'([\w:-]+)\((.*)\)', text, re.S)
    if match is None:
        return None
    name, raw = match.groups()
    return name, name.lower().replace('-', '').replace('_', ''), tuple(_function_arguments(raw))


_cached_function_call = lru_cache(maxsize=1024)(_function_call)

_NUMBER_LITERAL = re.compile(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?')
_REFERENCE = re.compile(r'\$\{[^}]+\}')
_FIELD_PATH = re.compile(r'\$\{[^{}]*\}?')  # one field, also without its closing bracket


def _text_of(value):
    """A mapped value inside other text, as "Order ${input.id}": nothing for a missing one, else as in JSON."""
    if isinstance(value, str): return value
    if value is None: return ''
    from .json_exact import dumps_exact, scalar_text
    if isinstance(value, (bool, dict, list, tuple)): return dumps_exact(value, ensure_ascii=False, separators=(',', ':'), default=str)
    text = scalar_text(value)
    return str(value) if text is None else text


_ONE_TEXT = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""", re.DOTALL)
_LINE_BREAKS = {'\n': '\\n', '\r': '\\r', '\\\n': '\\\\\\n', '\\\r': '\\\\\\r'}


def quoted_literal(text):
    """The value of a quoted constant. It may span several lines, as typed in a text area, and a backslash
    sequence that is no escape, as in "C:\\Users", is kept as written."""
    try:
        return ast.literal_eval(text)
    except (SyntaxError, ValueError):
        if not _ONE_TEXT.fullmatch(text): raise
    try:
        return ast.literal_eval(re.sub(r'\\.|[\r\n]', lambda part: _LINE_BREAKS.get(part[0], part[0]), text, flags=re.DOTALL))
    except (SyntaxError, ValueError):
        return text[1:-1]


def _literal(text: str):
    """Classify a mapping literal: ('value', v) for an immutable constant, ('eval', None) for a
    quoted literal that must be evaluated each time (it may build a mutable value), else ('', None)."""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        try: value = quoted_literal(text)
        except (SyntaxError, ValueError): return 'value', text[1:-1]
        return ('value', value) if isinstance(value, str) else ('eval', None)
    lowered = text.lower()
    if lowered in ('true', 'true()'): return 'value', True
    if lowered in ('false', 'false()'): return 'value', False
    if lowered in ('null', '()'): return 'value', None
    if _NUMBER_LITERAL.fullmatch(text):
        # Identifiers such as 007 or 00012345 keep their leading zeros as text.
        if re.match(r'[+-]?0\d', text): return 'value', text
        # A literal no float can hold (1.123456789012345678901) stays an exact Decimal.
        return 'value', _exact_json_float(text) if any(char in text for char in '.eE') else int(text)
    return '', None


_cached_literal = lru_cache(maxsize=4096)(_literal)


def rewrite_references(expression: str, rewrite) -> str:
    """Normalize references while preserving quoted string constants verbatim."""
    result = []; index = 0; quote = None; escaped = False
    while index < len(expression):
        char = expression[index]
        if quote:
            result.append(char)
            if escaped: escaped = False
            elif char == '\\': escaped = True
            elif char == quote: quote = None
        elif char in ('"', "'"):
            quote = char; result.append(char)
        elif expression[index:index + 2] == '${':
            end = expression.find('}', index + 2)
            if end < 0: result.append(expression[index:]); break
            result.append(rewrite(expression[index:end + 1])); index = end
        else: result.append(char)
        index += 1
    return ''.join(result)


def _any_item_condition(condition, resolve):
    """Evaluate one filter row against the same item at each repeated path."""
    paths = {}
    def collect(ref):
        if ref.startswith('${input.'):
            paths[ref] = ref[len('${input.'):-1].split('.')
        return ref
    rewrite_references(condition, collect)
    if not paths:
        return evaluate_condition(condition, resolve)
    if any(parts[0] == 'request' for parts in paths.values()):
        # Preserve legacy resolvers that only expose the request subtree.
        paths = {ref: parts[1:] for ref, parts in paths.items() if parts[0] == 'request'}
        request = resolve('${input.request}')
    else:
        # Resolve only the referenced roots. Rule preview resolvers accept
        # individual paths and need not expose the full input envelope.
        request = {key: resolve('${input.' + key + '}') for key in {p[0] for p in paths.values()}}

    def descend(pending, values):
        while pending:
            current, remaining = pending.pop()
            if isinstance(current, list):
                repeated = {}
                for ref, parts in remaining.items():
                    if parts and parts[0].isdecimal():
                        values[ref] = get_path(current, '.'.join(parts))
                    else:
                        repeated[ref] = parts
                if not repeated:
                    continue
                return any(descend([*pending, (item, repeated)], dict(values)) for item in current)
            groups = {}
            for ref, parts in remaining.items():
                if not parts:
                    values[ref] = current
                    continue
                groups.setdefault(parts[0], {})[ref] = parts[1:]
            for field, children in groups.items():
                pending.append((current.get(field) if isinstance(current, dict) else None, children))
        return evaluate_condition(condition, lambda ref: values[ref] if ref in values else resolve(ref), _item=True)
    return descend([(request, paths)], {})


_NUMERIC_TEXT = re.compile(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?')


def _quoted_literal(text: str) -> bool:
    return len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'")


def _is_number(value) -> bool:
    return (type(value) in (int, float) or isinstance(value, Decimal)) and not isinstance(value, bool)


def _numeric_operands(left, right, left_quoted: bool, right_quoted: bool):
    """Make operands from different sources comparable: numeric text and a number, an exact database
    amount and a JSON number, a database date and ISO text."""
    if type(left) is not type(right):
        left, right = _data_operand(left), _data_operand(right)
    def convert(value, quoted):
        if quoted or not isinstance(value, str) or not _NUMERIC_TEXT.fullmatch(value.strip()):
            return None
        try: return Decimal(value.strip())
        except ArithmeticError: return None

    def as_decimal(number):
        try: return Decimal(str(number)) if isinstance(number, float) else Decimal(number)
        except (ArithmeticError, ValueError): return number

    if _is_number(left) and isinstance(right, str):
        converted = convert(right, right_quoted)
        if converted is not None and (not isinstance(left, float) or math.isfinite(left)):
            return as_decimal(left), converted
    elif _is_number(right) and isinstance(left, str):
        converted = convert(left, left_quoted)
        if converted is not None and (not isinstance(right, float) or math.isfinite(right)):
            return converted, as_decimal(right)
    elif isinstance(left, Decimal) and type(right) is float and math.isfinite(right):
        return left, as_decimal(right)
    elif isinstance(right, Decimal) and type(left) is float and math.isfinite(left):
        return as_decimal(left), right
    return left, right


_BOOLEAN_TEXT = {'true': True, 'false': False, '1': True, '0': False}


def _boolean_operands(left, right, left_quoted: bool, right_quoted: bool):
    """XML, CSV and query strings carry booleans as text: "true" = true, like XPath 2.0's xs:boolean cast.
    A quoted literal in the condition itself still compares as text."""
    def convert(value, quoted):
        if quoted or not isinstance(value, str): return None
        text = value.strip()
        return _BOOLEAN_TEXT.get(text.lower() if text.lower() in ('true', 'false') else text)
    if isinstance(left, bool) and isinstance(right, str):
        converted = convert(right, right_quoted)
        if converted is not None: return left, converted
    elif isinstance(right, bool) and isinstance(left, str):
        converted = convert(left, left_quoted)
        if converted is not None: return converted, right
    return left, right


def _condition_type(value) -> str:
    if value is None: return 'null'
    if isinstance(value, bool): return 'boolean'
    if _is_number(value): return 'number'
    if isinstance(value, str): return 'text'
    if isinstance(value, dict): return 'object'
    if isinstance(value, (list, tuple)): return 'array'
    return type(value).__name__


_FOREIGN_COMPARISONS = {'===': '=', '!==': '!=', '<>': '!=', '=>': '>=', '=<': '<='}
_WORD_COMPARISONS = {'eq': '=', 'ne': '!=', 'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<='}
_COMPARISON = re.compile(r'!=|>=|<=|==|=|>|<')


@lru_cache(maxsize=4096)
def condition_mistake(text: str) -> str:
    """Say what to write instead of an operator this condition language does not have, or ''.

    Without this check such a condition has one fixed result for every message: ``${status} === "OPEN"``
    compares with the text ``= "OPEN"`` and ``${count} eq 5`` is non-empty text. Quoted text, references and
    the arguments of a function are skipped. frontend/src/conditionSyntax.ts applies the same rules.
    """
    masked, literals, groups = [], [], []
    index, size = 0, len(text)
    while index < size:
        char = text[index]
        if char in '"\'':
            end = index + 1
            while end < size and text[end] != char: end += 2 if text[end] == '\\' else 1
            if end >= size: return ''
            literals.append(text[index + 1:end]); masked.append('\x03')
        elif text.startswith('${', index):
            end = text.find('}', index)
            if end < 0: return ''
            masked.append('\x02')
        elif char in '([':
            depth, quote, end = 1, '', index + 1
            while end < size:
                inner = text[end]
                if quote:
                    if inner == '\\': end += 1
                    elif inner == quote: quote = ''
                elif inner in '"\'': quote = inner
                elif inner in '([': depth += 1
                elif inner in ')]':
                    depth -= 1
                    if not depth: break
                end += 1
            if end >= size: return ''
            call = re.search(r'[\w-]+$', text[:index])
            if char == '(' and (not call or call[0].lower() in ('not', 'and', 'or', 'any-item')): groups.append(text[index + 1:end])
            masked.append('(\x04)')
        else:
            end = index; masked.append(char)
        index = end + 1
    plain = ''.join(masked)
    found = re.search(r'===|!==|<>|=>|=<(?![A-Za-z/?!])', plain)
    if found: return f'use {_FOREIGN_COMPARISONS[found[0]]} instead of {found[0]}'
    for part in re.split(r'\s(?:and|or)\s', plain, flags=re.I):
        part = re.sub(r'^not\s+', '', part.strip(), flags=re.I)
        if re.match(r'!(?!=)\s*(?:\x02|[\w-]*\()', part): return 'use not(...) instead of !'
        compared = len(_COMPARISON.findall(part))
        for symbol, word in (('&&', 'and'), ('||', 'or')):
            if symbol not in part or any(symbol in literal for literal in literals): continue
            pieces = part.split(symbol)
            sides = _COMPARISON.split(part)
            # One comparison of two texts built the same way, ${a}||${b} = ${c}||${d}, is a composite key.
            if compared == 1 and sides[0].count(symbol) == sides[1].count(symbol): continue
            spaced = re.search(r'\s' + re.escape(symbol) + r'\s.*[\x02(]', part, re.S)
            if spaced or sum(bool(_COMPARISON.search(piece)) for piece in pieces) > 1: return f'use {word} instead of {symbol}'
        if compared: continue
        operand = r'(?:\x02|\x03|[\w.-]+(?:\(\x04\))?)'
        words = re.fullmatch(operand + r'\s+(eq|ne|gt|ge|lt|le)\s+' + operand, part)
        if words and ('\x02' in part or '(' in part): return f'use {_WORD_COMPARISONS[words[1]]} instead of {words[1]}'
        missing = re.fullmatch(r'(?:\x02|[\w-]+\(\x04\))\s+is\s+(not\s+)?(null|empty)', part, re.I)
        if missing:
            value = 'null' if missing[2].lower() == 'null' else '""'
            return f'use {"!=" if missing[1] else "="} {value} instead of is {"not " if missing[1] else ""}{missing[2].lower()}'
        if re.fullmatch(r'(?:\x02|[\w-]+\(\x04\))\s+(?:not\s+)?in\s+\(\x04\)', part, re.I):
            return 'compare with each value and join the comparisons with or, instead of in (...)'
    return next(filter(None, map(condition_mistake, groups)), '')


def evaluate_condition(expression: Any, resolve, *, _item=False) -> bool:
    """Evaluate conditions without splitting literals, references or function arguments.

    Logical operators have conventional precedence (not, and, or). The caller
    resolves operands in its own document or repeating-element scope.
    """
    text = str(expression or '').strip()
    if not text: return False
    mistake = condition_mistake(text)
    if mistake: raise ValueError(f'The condition {text} is not valid: {mistake}')
    tokens = []
    depth = 0
    quote = None
    escaped = False
    reference = False
    for index, char in enumerate(text):
        if quote:
            if escaped: escaped = False
            elif char == '\\': escaped = True
            elif char == quote: quote = None
            continue
        if reference:
            if char == '}': reference = False
            continue
        if char in ('"', "'"): quote = char; continue
        if text[index:index + 2] == '${': reference = True; continue
        if char in '([': depth += 1; continue
        if char in ')]':
            depth -= 1
            if depth < 0: raise ValueError('Unbalanced condition parentheses')
            continue
        if depth == 0: tokens.append(index)
    if quote or reference or depth: raise ValueError('Unclosed condition literal, reference or parentheses')
    # Only unwrap a single call. A second predicate or a parenthesized
    # expression after the call must be combined by the outer logical operator.
    if (text.startswith('any-item(') and text.endswith(')')
            and tokens == list(range(len('any-item')))):
        return _any_item_condition(text[len('any-item('):-1], resolve)
    # No top-level tokens means an enclosing pair of parentheses, provided it
    # spans the whole expression rather than a function call.
    if text.startswith('(') and text.endswith(')') and not tokens:
        return evaluate_condition(text[1:-1], resolve, _item=_item)
    for keyword, reducer in (('or', any), ('and', all)):
        cuts = [index for index in tokens if text[index:index + len(keyword)].lower() == keyword
                and (index == 0 or text[index - 1].isspace())
                and (index + len(keyword) == len(text) or text[index + len(keyword)].isspace())]
        if cuts:
            parts = []; start = 0
            for index in cuts:
                parts.append(text[start:index]); start = index + len(keyword)
            parts.append(text[start:])
            if any(not part.strip() for part in parts): raise ValueError('Missing logical condition operand')
            return reducer(evaluate_condition(part, resolve, _item=_item) for part in parts)
    if re.match(r'^not\s*\(', text, re.I) or re.match(r'^not\s+', text, re.I):
        return not evaluate_condition(text[3:].strip(), resolve, _item=_item)
    for index in tokens:
        operator = next((op for op in ('!=', '>=', '<=', '==', '=', '>', '<') if text.startswith(op, index)), None)
        if not operator: continue
        left_text, right_text = text[:index].strip(), text[index + len(operator):].strip()
        if not left_text or not right_text: raise ValueError('Missing comparison operand')
        left, right = resolve(left_text), resolve(right_text)
        if _item and type(right) in (int, float) and left_text.startswith('${input.'):
            # XML samples often expose numeric text. Quoted literals still compare as text.
            if isinstance(left, str) and re.fullmatch(r'[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', left.strip()):
                left, right = Decimal(left.strip()), Decimal(str(right))
            elif isinstance(left, bool):
                return operator == '!='
        # Numeric text from data (XML, CSV, query strings) compares numerically
        # with a number: "1500" > 1000 and "200" = 200 are true. A quoted
        # literal in the condition itself still compares as text.
        left, right = _numeric_operands(left, right, _quoted_literal(left_text), _quoted_literal(right_text))
        if operator in ('=', '==', '!='):
            left, right = _boolean_operands(left, right, _quoted_literal(left_text), _quoted_literal(right_text))
            same = mapping_group_identity(left) == mapping_group_identity(right)
            return not same if operator == '!=' else same
        # Missing values ('' or null) never satisfy an ordering comparison.
        if left is None or right is None or left == '' or right == '': return False
        try:
            if operator == '>': return left > right
            if operator == '<': return left < right
            if operator == '>=': return left >= right
            return left <= right
        except TypeError:
            # Incomparable types stay False: the exported Python engines and the
            # condition-parity contract define this result. Make it visible.
            logging.getLogger(__name__).warning(
                'Condition %r compares %s with %s; the comparison is false',
                text, _condition_type(left), _condition_type(right))
            return False
    return bool(resolve(text))


INPUT_OCCURRENCES = '$occurrences'


def activity_occurrence_rules(mappings: dict) -> list[dict]:
    values = mappings.get(INPUT_OCCURRENCES)
    if not isinstance(values, list): return []
    return [rule for rule in values if isinstance(rule, dict) and isinstance(rule.get('target'), str)
            and rule.get('target') and isinstance(rule.get('occurrenceId'), str) and rule.get('occurrenceId')]


def active_mapping_rules(rules):
    """Keep drafts out of execution, including children owned by an inactive loop."""
    rules = [rule for rule in rules if isinstance(rule, dict) and rule.get('target')]

    def enabled(rule):
        return rule.get('enabled') is not False and not rule.get('pending')

    def loop_keys(state):
        return {(rule.get('occurrenceId'), str(rule['target']).strip('.')) for rule in rules
                if enabled(rule) == state and str(rule.get('operator') or rule.get('$rule') or '').lower()
                in ('for-each', 'for-each-group')}

    closed = loop_keys(False)
    if closed:
        closed.difference_update(loop_keys(True))

    def below_inactive_loop(rule):
        if not closed:
            return False
        scope = rule.get('parentOccurrenceId') if rule.get('duplicateOf') else rule.get('occurrenceId')
        path = str(rule['target']).strip('.')
        while '.' in path:
            path = path.rsplit('.', 1)[0]
            if (scope, path) in closed:
                return True
        return False

    inactive = set()
    children = {}
    for rule in rules:
        occurrence = rule.get('occurrenceId')
        if occurrence and rule.get('duplicateOf'):
            children.setdefault(rule.get('parentOccurrenceId'), []).append(occurrence)
            if not enabled(rule) or below_inactive_loop(rule) or (
                    'constant' not in rule and not str(rule.get('select') or rule.get('source') or '').strip()):
                inactive.add(occurrence)
    pending = list(inactive)
    for occurrence in pending:
        for child in children.get(occurrence, ()):
            if child not in inactive:
                inactive.add(child)
                pending.append(child)
    return [rule for rule in rules if enabled(rule) and rule.get('occurrenceId') not in inactive
            and not below_inactive_loop(rule)]


@lru_cache(maxsize=1)
def _mapper_function_names() -> frozenset:
    """Every function _apply_function accepts, read from its source once: it takes some 40 ms."""
    import inspect
    functions = {'true', 'false', 'current', 'currentelement', 'currentgroup', 'currentgroupingkey', 'parentitem', 'position', 'xpath', 'xpath1', 'xpath2',
                 'getminaproperty', 'project:getminaproperty'}
    for node in ast.walk(ast.parse(inspect.getsource(_apply_function))):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == 'key':
            for comparator in node.comparators:
                for item in ast.walk(comparator):
                    if isinstance(item, ast.Constant) and isinstance(item.value, str): functions.add(item.value)
    return frozenset(functions)


def validate_mapping_rules(mappings: Any, schema: Any = None, input_types: dict | None = None, custom_functions: list | None = None) -> list[str]:
    """Reject invalid literal mappings before compiling a deployable archive.

    References and function results remain dynamic and are checked at execution.
    Legacy untyped mappings are retained; schema/targetType metadata is authoritative.
    """
    types = {field['path']: field['type'] + ('[]' if field.get('repeatPath') == field['path'] else '')
             for field in flatten_schema(schema)} if schema else {}
    types.update(input_types or {})
    rules = [{'target': key, **(value if isinstance(value, dict) and '$rule' in value else {'source': value})}
             for key, value in mappings.items() if key != INPUT_OCCURRENCES] + activity_occurrence_rules(mappings) if isinstance(mappings, dict) else mappings or []
    rules = active_mapping_rules(rules)
    if not rules: return []
    errors = []
    string_types = {'string', 'binary', 'normalizedstring', 'token', 'date', 'datetime', 'time', 'anyuri', 'language', 'name', 'ncname', 'id', 'idref', 'hexbinary', 'base64binary'}
    numeric_types = {'number', 'decimal', 'double', 'float'}
    integer_types = {'integer', 'int', 'long', 'short', 'byte', 'nonnegativeinteger', 'positiveinteger'}
    functions = set(_mapper_function_names())
    functions.update(('custom:' + item['name']).lower().replace('-', '').replace('_', '') for item in custom_functions or [] if item.get('name'))

    def condition(value, label):
        if syntax(value, label) and isinstance(value, str) and (mistake := condition_mistake(value.strip())):
            errors.append(f'{label}: {mistake}')

    def syntax(value, label):
        if not isinstance(value, str): return True
        stack, quote, escaped, unquoted = [], '', False, ''
        for char in value:
            if quote:
                if escaped: escaped = False
                elif char == '\\': escaped = True
                elif char == quote: quote = ''
                unquoted += ' '
            elif char in ('"', "'"): quote = char; unquoted += ' '
            else:
                unquoted += char
                if char in '([{': stack.append(char)
                elif char in ')]}' and (not stack or stack.pop() != {')':'(', ']':'[', '}':'{'}[char]):
                    errors.append(f'{label}: mismatched expression brackets'); return False
        if quote or stack:
            errors.append(f'{label}: close the expression quotes and brackets'); return False
        for name in re.findall(r'([\w:-]+)\s*\(', unquoted):
            if name.lower() in ('and', 'or'): continue
            if name.lower().replace('-', '').replace('_', '') not in functions:
                errors.append(f'{label}: unsupported mapper function {name}'); return False
        return True

    def check(value, kind, label, constant=False):
        if (value is None or value == '') and not constant: return
        if not constant and isinstance(value, str) and value.startswith('__mina_constant__:'):
            try:
                value = json.loads(value.split(':', 1)[1])
            except ValueError:
                errors.append(f'{label}: invalid saved literal')
                return
            constant = True
        variants = kind if isinstance(kind, list) else [kind] if str(kind).endswith('[]') else str(kind or 'any').split('|')
        if len(variants) > 1:
            failures = []
            for variant in variants:
                before = len(errors)
                check(value, variant, label, constant)
                if len(errors) == before: return
                failures.extend(errors[before:]); del errors[before:]
            errors.append(failures[0]); return
        expected = str(kind or 'any').lower().replace('xsd:', '').replace('xs:', '')
        quoted = False
        parsed = value
        if isinstance(value, str) and not constant:
            text = value.strip()
            if not syntax(text, label): return
            if text[:1] in ('"', "'"):
                try:
                    parsed = quoted_literal(text)
                    quoted = isinstance(parsed, str)
                except (SyntaxError, ValueError):
                    errors.append(f'{label}: close the string with matching single or double quotes')
                    return
            elif is_loop_focus_expression(text) or '${' in text or re.fullmatch(r'[\w:-]+\(.*\)', text, re.S) or re.fullmatch(r'[A-Za-z_@\x80-\U0010ffff][\w@\x80-\U0010ffff-]*(?:\.[\w@\x80-\U0010ffff-]+|\[\d+\])+', text):
                return
            else:
                try: parsed = json.loads(text)
                except (ValueError, TypeError): parsed = text
        valid = True
        if expected in string_types: valid = isinstance(parsed, str) and (constant or quoted)
        elif expected in numeric_types: valid = isinstance(parsed, (int, float)) and not isinstance(parsed, bool) and not quoted
        elif expected in integer_types:
            valid = isinstance(parsed, int) and not isinstance(parsed, bool) and not quoted
            if valid and expected == 'nonnegativeinteger': valid = parsed >= 0
            if valid and expected == 'positiveinteger': valid = parsed > 0
        elif expected in ('boolean', 'bool'): valid = isinstance(parsed, bool) and not quoted
        elif expected == 'null': valid = parsed is None
        elif expected in ('object', 'json', 'complex'): valid = isinstance(parsed, dict)
        elif expected == 'array' or expected.endswith('[]'):
            valid = isinstance(parsed, list)
            if expected.endswith('[]'):
                item_type = str(kind)[:-2]
                if valid:
                    for index, item in enumerate(parsed, 1):
                        check(item, item_type, f'{label}[{index}]', constant=True)
                else:
                    check(value, item_type, label, constant)
                return
        elif expected in ('any', 'anytype'): return
        if not valid:
            guidance = 'string literals require matching single or double quotes' if expected in string_types else f'expected {kind} literal without quotes' if expected in numeric_types | integer_types | {'boolean', 'bool'} else f'expected {kind}'
            errors.append(f'{label}: {guidance}')

    for rule in rules:
        target = rule.get('target', '')
        kind = types.get(target) or rule.get('targetType') or 'any'
        operator = rule.get('operator') or rule.get('$rule')
        for function in rule.get('functions') or []:
            name = function if isinstance(function, str) else function.get('name', '')
            if str(name).lower().replace('-', '').replace('_', '') not in functions:
                errors.append(f'{target}: unsupported mapper function {name}')
        if operator in ('for-each', 'for-each-group'):
            syntax(rule.get('select') or rule.get('source'), target)
            if operator == 'for-each-group':
                syntax(rule.get('groupBy'), f'{target} grouping key')
            syntax(rule.get('itemExpression'), f'{target} item value')
            syntax(rule.get('sortBy'), f'{target} sort key')
            if rule.get('sortOrder') not in (None, '', 'ascending', 'descending'):
                errors.append(f'{target}: invalid sort order')
            try:
                for name, expression in mapping_loop_bindings(rule):
                    syntax(expression, f'{target} variable {name}')
            except ValueError as error:
                errors.append(f'{target}: {error}')
            if rule.get('itemExpression') and any(
                    other['target'].startswith(target + '.')
                    and (other.get('parentOccurrenceId') if other.get('duplicateOf') else other.get('occurrenceId')) == rule.get('occurrenceId')
                    for other in rules):
                errors.append(f'{target}: clear Item value or remove the child mappings')
            continue
        if 'constant' in rule: check(rule['constant'], kind, target, constant=True)
        elif operator == 'choose':
            branches = rule.get('whens')
            if branches is None:
                try: branches = json.loads(rule.get('source') or '[]')
                except (ValueError, TypeError): branches = []
            if not isinstance(branches, list) or not branches:
                errors.append(f'{target}: at least one When condition is required')
                continue
            for index, branch in enumerate(branches):
                if not str(branch.get('condition') or '').strip(): errors.append(f'{target} When {index + 1}: condition is empty')
                condition(branch.get('condition'), f'{target} When {index + 1} condition')
                check(branch.get('source'), kind, f'{target} When {index + 1}')
            check(rule.get('otherwise'), kind, f'{target} Otherwise')
        else:
            if operator in ('if', 'when-otherwise') and not str(rule.get('condition') or '').strip(): errors.append(f'{target}: condition is empty')
            if operator in ('if', 'when-otherwise'): condition(rule.get('condition'), f'{target} condition')
            check(rule.get('select') or rule.get('source'), kind, target)
            if 'otherwise' in rule: check(rule['otherwise'], kind, f'{target} Otherwise')
    return errors


def execute(document: Any, mappings: Any, options: dict | None = None) -> dict:
    """Execute BW-style mapping statements, including nested repeating targets."""
    if isinstance(document, dict) and isinstance(document.get('activities'), dict):
        document = dict(document)
        for activity_id, record in document['activities'].items():
            if not isinstance(record, dict) or 'output' not in record: continue
            name = re.sub(r'[^A-Za-z0-9_-]+', '-', str(record.get('name') or activity_id).strip())
            name = re.sub(r'-+', '-', name).strip('-') or 'Activity'
            for alias in (activity_id, name): document.setdefault(alias, record['output'])
    options = options or {}
    started = clock.monotonic(); steps = 0
    # The time limit stops runaway mappings; the step limit only bounds work per
    # call. 100,000 steps failed ordinary 10,000-record mappings.
    maximum_steps = int(options.get('maxIterations') or DEFAULT_MAX_STEPS)
    maximum_ms = int(options.get('maxExecutionMs') or 30000)
    if maximum_steps < 1 or maximum_ms < 1: raise ValueError('Execution limits must be positive')
    cancelled = options.get('_cancelled')
    cancelled = cancelled if callable(cancelled) else None
    def tick():
        nonlocal steps
        steps += 1
        if steps > maximum_steps:
            raise MappingExecutionLimit(f'Transformation exceeds {maximum_steps} evaluation steps; '
                                        'raise "Maximum evaluation steps" (maxIterations) in the mapping settings')
        # Reading the clock and the cancel flag on every step cost 6% of large mappings.
        if steps & 255 == 0 or steps == 1:
            if cancelled is not None and cancelled(): raise MappingExecutionLimit('Transformation cancelled')
            if (clock.monotonic() - started) * 1000 > maximum_ms:
                raise MappingExecutionLimit(f'Transformation execution deadline of {maximum_ms} ms exceeded; '
                                            'raise "Execution limit (ms)" (maxExecutionMs) in the mapping settings')
    xml_root = None
    source_types = options.get('sourceTypeOverrides') or {}
    if isinstance(source_types, str): source_types = json.loads(source_types)
    allowed_source_types = {'string', 'int', 'integer', 'long', 'short', 'byte', 'number', 'decimal', 'double', 'float', 'boolean', 'date', 'datetime', 'time'}
    if not isinstance(source_types, dict) or any(not isinstance(value, str) or value.lower() not in allowed_source_types for value in source_types.values()):
        raise ValueError('Source type overrides must map source paths to scalar types')
    source_types = {_clean_path(path): value.lower() for path, value in source_types.items()}
    source_coercions = options.get('sourceCoercions') or {}
    coerced_values, refused_sources = {}, {}
    if source_coercions:
        from .mapper_coercions import validate_source_coercions
        validate_source_coercions(source_coercions)

    def coercion_value(path):
        from .mapper_coercions import source_view
        name, *child = re.split(r'(?=[.\[])', path.removeprefix('coerced.'), maxsplit=1)
        if name not in source_coercions:
            raise ValueError(f'DataCompose source coercion {name!r} was not found')
        if name not in coerced_values:
            rule = source_coercions[name]
            source_path = rule['path']
            value = get_path(document, source_path)
            if options.get('_mapperSample') and isinstance(document, dict) and 'activities' not in document:
                # Map & Test can take a plain sample of the referenced activity's output.
                upstream = re.fullmatch(r'activities\.[^.]+\.output((?:\.|\[).*)?', source_path)
                if upstream:
                    value = get_path(document.get('last'), (upstream[1] or '').lstrip('.'))
            if name in refused_sources: raise refused_sources[name]
            try:
                coerced_values[name] = source_view(value, rule, name, tick,
                                                   options.get('xmlSchemaDocuments'))
            except Exception as error:
                # Every rule that reads this source fails for the same reason: report it once.
                error._minaShared = name
                refused_sources[name] = error
                raise
        return get_path(coerced_values[name], child[0].lstrip('.')) if child else coerced_values[name]

    def typed_source(path, value):
        kind = source_types.get(path)
        if not kind and options.get('_mapperSample'):
            kinds = {source_types[key] for key in ('input.' + path, 'last.' + path) if key in source_types}
            if len(kinds) == 1: kind = kinds.pop()
        if not kind or value is _OMIT: return value
        try:
            return [_coerce(item, kind, 'safe') for item in value] if isinstance(value, list) else _coerce(value, kind, 'safe')
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f'Source {path} could not be converted to {kind}: {exc}') from exc

    # Set while a repeating rule resolves its collection: a path that crosses
    # arrays then yields one flat sequence, as XPath does.
    sequence_paths = False

    properties = document.get('properties') if isinstance(document, dict) else None
    properties = properties if isinstance(properties, dict) else {}

    def lookup(value, path, missing=None):
        if value is document and (path.startswith('properties.') or path in properties and path.startswith('connections.')):
            return property_value(properties, path.removeprefix('properties.'), missing, flatten=sequence_paths)
        return get_path(value, path, missing, flatten=sequence_paths)

    def xml_path(path, missing=None):
        value = lookup(document, path, missing)
        head, separator, tail = path.partition('.')
        if value is missing and head not in {'input', 'last', 'activities', 'context', 'properties', 'vars', 'tasks'}:
            return lookup(document, 'activities.' + head + '.output' + separator + tail, missing)
        return value

    def sample_path(path, missing=None):
        value = lookup(document, path, missing)
        if value is not missing:
            return value
        root, _, relative = path.partition('.')
        if root in document or path in document or '[' in root:
            return missing
        if root == 'activities':
            match = re.fullmatch(r'[^.]+\.output((?:\.|\[).*)?', relative)
            if match:
                return lookup(document['last'], (match[1] or '').lstrip('.'), missing)
        elif relative and root not in {'input', 'last', 'properties', 'vars', 'context', 'tasks', 'coerced'}:
            # A standalone sample can stand in for the named upstream output.
            return lookup(document['last'], relative, missing)
        return missing

    def get_xml_root():
        if 'xml' in refused_xml: raise refused_xml['xml']
        try: return read_xml_root()
        except Exception as error:
            error._minaShared = 'xml source'
            refused_xml['xml'] = error
            raise

    refused_xml = {}

    def read_xml_root():
        nonlocal xml_root
        if xml_root is None:
            from .mapper_xml import etree, parse_xml, xml_source_errors
            source = options.get('xmlSource')
            if isinstance(source, str) and not source.lstrip().startswith('<'):
                source = xml_path(_clean_path(source))
                if source is None: raise ValueError('The configured DataCompose XML source is missing')
            if source is None:
                from .mapper_xml import xpath_context_source
                source = xpath_context_source(document.get('last', document) if isinstance(document, dict) else document)
            try: xml_root = parse_xml(source)
            except etree.XMLSyntaxError as error:
                errors = xml_source_errors(source)
                if len(errors) < 2: raise
                from .input_report import ValueErrors, report
                raise report('The XML source is not valid', errors, fault_type='XMLSyntaxError', kind=ValueErrors) from error
        return xml_root

    def xml_bindings():
        variables = options.get('xmlVariables') or {}
        if isinstance(variables, str): variables = json.loads(variables)
        if not isinstance(variables, dict): raise ValueError('XML variables must be a JSON object')
        return {name: typed_source(_clean_path(value), xml_path(_clean_path(value))) if isinstance(value, str) and value.startswith('${') and value.endswith('}') else value
                for name, value in variables.items()}

    stylesheet = options.get('xmlStylesheet')
    schema = options.get('targetSchema')
    if schema is not False and not schema:
        schema = options.get('targetSchemaText')
    if schema is False and options.get('validateOutput', True):
        raise ValueError('Target schema validation failed: result is prohibited by schema')
    if options.get('nativeOnly') and (stylesheet or options.get('generatedXmlBinding')):
        raise ValueError('Visual-only mapping requires visual rules. Remove the stylesheet binding from this activity.')
    if options.get('generatedXmlBinding'):
        from .mapper_binding import generate_binding
        source_schema = options.get('sourceSchemaText') or ''
        stylesheet = generate_binding(mappings, schema or '', source_schema if source_schema.lstrip().startswith('<') else '',
                                      preferences=options.get('xmlBindingPreferences'))
    if stylesheet:
        from .mapper_xml import element_value, etree, transform_xml, xml_result_shape
        root = transform_xml(get_xml_root(), stylesheet, timeout=min(30, maximum_ms / 1000), variables=xml_bindings(),
                             properties=document.get('properties') if isinstance(document, dict) else None,
                             element_variables=options.get('bwXmlElementVariables', False))
        tick()
        shape = None
        if isinstance(schema, str) and schema.lstrip().startswith('<'):
            shape = xml_result_shape(root, schema, options.get('xmlSchemaDocuments'),
                                     options.get('xmlTargetSchemaPath', ''), validate=options.get('validateOutput', True))
        elif schema and options.get('validateOutput', True):
            raise ValueError('An XSLT binding requires an XSD target contract')
        xml = etree.tostring(root, encoding='unicode')
        maximum_kb = int(options.get('maxOutputSizeKb') or 0)
        if maximum_kb and len(xml.encode('utf-8')) > maximum_kb * 1024:
            raise ValueError(f'Mapped output exceeds {maximum_kb} KB limit')
        value = element_value(root, shape=shape)
        return {root.tag.rsplit('}', 1)[-1]: element_value(root, local_names=True, shape=shape),
                'xmlString': xml, 'xml': xml, 'root': root.tag, 'value': value}
    loop_contexts = []
    task_group_focus = activity_group_focus(document) if isinstance(document, dict) else ()
    custom_functions = {item['name']: item for item in options.get('customFunctions', []) if item.get('name')}
    lookup_tables = options.get('lookupTables', {})
    error_behavior = str(options.get('onMappingError') or 'fail').lower()
    diagnostics = options.get('_mappingDiagnostics')
    complete_report = isinstance(diagnostics, MappingReport)
    collect_errors = complete_report or options.get('_mapperSample') is True and isinstance(diagnostics, dict)
    error_limit = diagnostics.limit if complete_report else 100
    field_errors = {}
    failed_targets, shared_failures = set(), set()
    truncated = False
    unrecovered = False
    result: dict[str, Any] = {}
    raw_rules = [{'target': key, 'source': value} for key, value in mappings.items()] if isinstance(mappings, dict) else mappings or []
    rules = active_mapping_rules(raw_rules)
    loops = [rule for rule in rules if str(rule.get('operator', '')).lower() in ('for-each', 'for-each-group')
             or rule.get('duplicateOf') and str(rule.get('operator', '')).lower() == 'copy-of']
    loop_ids = {id(rule) for rule in loops}
    loop_plans = {}

    def under(path: str, parent: str) -> bool:
        return path.startswith(parent + '.')

    # A copy owns its child rules but runs in the scope of the surrounding occurrence.
    child_loops = {}
    for loop in loops:
        scope = loop.get('parentOccurrenceId') if loop.get('duplicateOf') else loop.get('occurrenceId')
        parents = (candidate for candidate in loops if candidate.get('occurrenceId') == scope
                   and under(str(loop['target']).strip('.'), str(candidate['target']).strip('.')))
        parent = max(parents, key=lambda candidate: len(candidate['target']), default=None)
        child_loops.setdefault(id(parent) if parent is not None else None, []).append(loop)
    for siblings in child_loops.values():
        siblings.sort(key=lambda rule: bool(rule.get('duplicateOf')))

    def merge_loop(output, target, generated, loop):
        if loop.get('duplicateOf') and not generated: return
        existing = get_path(output, target)
        if options.get('inputMappingSemantics') and isinstance(existing, dict) and existing and all(str(key).isdecimal() for key in existing):
            existing = [existing[key] for key in sorted(existing, key=int)]
        previous = existing if isinstance(existing, list) else [existing] if existing is not None else []
        # render_loop owns its output. Avoid cloning the entire subtree at each ancestor.
        set_path(output, target, [*previous, *generated] if previous else generated, owned=True)

    def resolve_value(rule: dict, scope: Any = _OMIT, scope_source: str = '', *, grouping_key=False, text_around=False):
        tick()
        if 'constant' in rule: return rule['constant']
        selection = rule.get('select') or rule.get('source', '')
        if (scope is not _OMIT and scope_source and isinstance(selection, str)
                and selection.startswith('${' + scope_source + '.') and selection.find('}') == len(selection) - 1
                and not scope_source.startswith('vars.')):
            path = selection[2:-1]
            return typed_source(path, lookup(scope, path[len(scope_source)+1:], _OMIT if rule.get('omitMissing') else None))
        def evaluate_source(expression: Any, bindings=None, depth=0):
            if not isinstance(expression, str): return expression
            text = expression.strip()
            if depth > 32: raise MappingExecutionLimit('Custom function recursion exceeded 32 calls')
            if bindings and text in bindings: return bindings[text]
            if not text: return None
            focused, value = resolve_loop_focus(text, loop_contexts or task_group_focus)
            if focused: return value
            if grouping_key and depth == 0 and re.fullmatch(r'[\w@#\x80-\U0010ffff-]+', text):
                return get_path(scope, text)
            # Literals are parsed once per distinct text, not once per record.
            kind, literal = (_cached_literal if len(text) <= 256 else _literal)(text)
            if kind == 'value': return literal
            if kind == 'eval':
                try: return quoted_literal(text)
                except (SyntaxError, ValueError): return text[1:-1]
            if text.startswith(('{', '[')):
                try: return json.loads(text, parse_float=_exact_json_float)
                except ValueError: pass
            call = (_cached_function_call if len(text) <= 512 else _function_call)(text)
            if call:
                function_name, name, arguments = call
                def argument(index):
                    return evaluate_source(arguments[index], bindings, depth + 1) if index < len(arguments) else None
                if name == 'ifthenelse':
                    return argument(1 if argument(0) else 2)
                if name in ('default', 'coalesce'):
                    for index in range(len(arguments)):
                        value = argument(index)
                        if value not in (None, ''):
                            return value
                    return None
                if name == 'switchcase' and len(arguments) >= 3:
                    # Evaluate only the selected result, like ifThenElse.
                    wanted = mapping_group_identity(argument(0))
                    for index in range(1, len(arguments) - 1, 2):
                        if mapping_group_identity(argument(index)) == wanted:
                            return argument(index + 1)
                    return argument(len(arguments) - 1) if len(arguments) % 2 == 0 else None
                values = [argument(index) for index in range(len(arguments))]
                if function_name in {'xpath', 'xpath1', 'xpath2'}:
                    from .mapper_xml import parse_xml, xpath_value
                    if not 1 <= len(values) <= 2: raise ValueError('xpath expects an expression and optional XML source')
                    root = get_xml_root() if len(values) == 1 else parse_xml(values[1])
                    version = {'xpath1': '1.0', 'xpath2': '2.0'}.get(function_name, str(options.get('xpathVersion') or '1.0'))
                    result = xpath_value(root, values[0], version, options.get('xmlNamespaces'), xml_bindings(),
                                         document.get('properties') if isinstance(document, dict) else None)
                    tick()
                    return result
                if name in ('getminaproperty', 'project:getminaproperty'):
                    # The same reading as inside xpath1/xpath2: a property that is not there gives empty text.
                    if len(values) != 1: raise ValueError('getMinaProperty expects one property name')
                    found = property_value(properties, str(values[0] or ''))
                    return '' if found is None else found
                if function_name.startswith('custom:'):
                    name = function_name.split(':', 1)[1]
                    definition = custom_functions.get(name)
                    if not definition: raise ValueError(f'Custom function {name!r} was not found in this project')
                    parameters = definition.get('parameters') or []
                    if len(values) != len(parameters): raise ValueError(f'Custom function {name!r} expects {len(parameters)} arguments, received {len(values)}')
                    return evaluate_source(definition.get('expression', ''), dict(zip(('$' + param for param in parameters), values)), depth + 1)
                return apply_function(function_name, values[0] if values else None, values[1:], lookup_tables=lookup_tables)
            source_path = _clean_path(text)
            if loop_contexts and (source_path == 'vars.currentGroup' or source_path.startswith(('vars.currentGroup.', 'vars.currentGroup['))):
                current, group = loop_contexts[-1][:2]
                return get_path(group if group is not None else [current], source_path[len('vars.currentGroup'):].lstrip('.'))
            if loop_contexts and (source_path == 'vars.current' or source_path.startswith(('vars.current.', 'vars.current['))):
                return get_path(loop_contexts[-1][0], source_path[len('vars.current'):].lstrip('.'))
            if loop_contexts and source_path == 'vars.groupKey':
                key = loop_contexts[-1][2]
                return None if key is _OMIT else key
            if source_path.startswith('vars.'):
                name, _, path = source_path[5:].partition('.')
                for frame in reversed(loop_contexts):
                    if name in frame[6]:
                        return get_path(frame[6][name], path)
            if (depth == 0 and '${' in text and not _REFERENCE.fullmatch(text)
                    and (options.get('inputMappingSemantics') or rule.get('inputTemplate')
                         or text_around and not _FIELD_PATH.fullmatch(text))):
                # Resolve each reference in the current loop frame. Single references
                # retain their native types and quoted literals were handled above.
                return re.sub(r'\$\{[^}]+\}', lambda match: _text_of(evaluate_source(match[0], bindings)), expression)
            relative = _relative_path(source_path, scope_source) if scope is not _OMIT else None
            # Only a direct field can be omitted. A nested function must see a
            # normal null so default(), exists() and strings never see _OMIT.
            missing = _OMIT if depth == 0 and rule.get('omitMissing') and _REFERENCE.fullmatch(text) else None
            if relative is not None:
                return typed_source(source_path, lookup(scope, relative, missing))
            for outer_item, _, _, _, _, outer_source, _ in reversed(loop_contexts):
                relative = _relative_path(source_path, outer_source) if outer_source else None
                if relative is not None:
                    return typed_source(source_path, lookup(outer_item, relative, missing))
            if source_path.startswith('coerced.'):
                return typed_source(source_path, coercion_value(source_path))
            if grouping_key and source_path.split('.', 1)[0] not in {'input', 'last', 'activities', 'properties', 'vars', 'context', 'tasks'}:
                local = get_path(scope, source_path)
                if local is not None or not text.startswith('${') or '.' not in source_path:
                    return local
            if options.get('_mapperSample'):
                return typed_source(source_path, sample_path(source_path, missing))
            # A sibling function can switch an activity input to this
            # evaluator. Keep the same absent-field fallback as plain inputs.
            if (options.get('inputMappingSemantics') and missing is None and depth == 0
                    and not loop_contexts and _REFERENCE.fullmatch(text)
                    and (source_path.partition('.')[0] in ('input', 'last', 'activities')
                         or source_path.partition('.')[0] in document.get('activities', {}))):
                absent = object()
                value = xml_path(source_path, absent)
                return typed_source(source_path, '' if value is absent else value)
            return typed_source(source_path, xml_path(source_path, missing) if options.get('inputMappingSemantics')
                                else lookup(document, source_path, missing))
        return evaluate_source(selection)

    def condition_passes(rule: dict, scope: Any = _OMIT, scope_source: str = '') -> bool:
        return evaluate_condition(rule.get('condition'), lambda text: resolve_value({'source': text}, scope, scope_source))

    def conditional_value(rule: dict, scope: Any = _OMIT, scope_source: str = ''):
        operator = str(rule.get('operator', '')).lower()
        if operator == 'choose':
            def branch_value(value: Any):
                return resolve_value({'source': value}, scope, scope_source, text_around=True)
            branches = rule.get('whens', []) or []
            if not branches and isinstance(rule.get('source'), str):
                try: branches = json.loads(rule['source'])
                except (TypeError, ValueError, json.JSONDecodeError): branches = []
            for branch in branches:
                if condition_passes({'condition': branch.get('condition', '')}, scope, scope_source):
                    return branch_value(branch.get('source', '')), True
            otherwise = rule.get('otherwise', _OMIT)
            return branch_value(otherwise), otherwise is not _OMIT
        if operator in ('if', 'when-otherwise') and not condition_passes(rule, scope, scope_source):
            if operator == 'if': return _OMIT, False
            return resolve_value({'source': rule.get('otherwise')}, scope, scope_source, text_around=True), True
        # Only a value can be text around fields: in a condition such text would count as true.
        return resolve_value(rule, scope, scope_source, text_around=True), True

    def recover_field(error, rule, target=None, source=None, *, recoverable=True):
        nonlocal truncated, unrecovered
        if isinstance(error, MappingExecutionLimit):
            raise error
        if collect_errors:
            lost = not recoverable or error_behavior not in ('skip-field', 'use-null')
            unrecovered |= lost
            target = target or str(rule['target']).strip('.')
            failed_targets.add(target)
            shared = getattr(error, '_minaShared', None)
            if shared in shared_failures or not lost and complete_report and not diagnostics.sample:
                return None if error_behavior == 'use-null' else _OMIT
            if shared: shared_failures.add(shared)
            source = str(source or rule.get('select') or rule.get('source') or '')[:512]
            functions = [item if isinstance(item, str) else item.get('name')
                         for item in rule.get('functions') or [] if isinstance(item, (str, dict))]
            several = getattr(error, 'errors', None)
            several = several if isinstance(several, list) and all(isinstance(item, str) for item in several) else []
            for message in several if len(several) > 1 else [
                    str(error.args[0]) if isinstance(error, KeyError) and error.args else str(error)]:
                if isinstance(error, TypeError) and message.startswith(('float()', 'int()')) and 'NoneType' in message:
                    message = 'Expected a number, but a source value is missing or null.'
                message = message[:512] or 'The mapping rule could not be evaluated.'
                key = (target, source, message)
                if len(field_errors) < error_limit:
                    field_errors.setdefault(key, {'target': target, 'source': source, 'message': message,
                                                  'functions': [name for name in functions if isinstance(name, str)]})
                elif key not in field_errors:
                    truncated = True
        elif not recoverable or error_behavior not in ('skip-field', 'use-null'):
            # Name the failing field in Run, Debug and the exported engine as Map & Test does.
            raise _field_error(error, str(rule.get('target') or '').strip('.'), loops, loop_contexts)
        return None if error_behavior == 'use-null' else _OMIT

    def check_output_numbers(value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError('The mapping produced a non-finite number. JSON requires a finite number.')
        if not isinstance(value, (dict, list, tuple)):
            return
        # Iterative walk: same ticks as the recursive form, without a call per scalar.
        pending = [value]
        while pending:
            current = pending.pop()
            for index, child in enumerate(current.values() if isinstance(current, dict) else current):
                if collect_errors or index % 256 == 255:
                    tick()
                kind = type(child)
                if kind is str or kind is int or kind is bool or child is None:
                    continue
                if isinstance(child, float):
                    if not math.isfinite(child):
                        raise ValueError('The mapping produced a non-finite number. JSON requires a finite number.')
                elif isinstance(child, (dict, list, tuple)):
                    pending.append(child)

    def mapped_value(rule: dict, value: Any, *, collection_item=False, target=None):
        try:
            if 'xmlOrderAliases' in rule:
                from .xml_names import translate_xml_order
                return translate_xml_order(value, rule['xmlOrderAliases']) or _OMIT
            value = transform_value(value, rule.get('functions', []), lookup_tables)
            if options.get('inputMappingSemantics') and rule.get('operator') == 'copy-of' and not rule.get('duplicateOf') and not isinstance(value, list):
                value = [] if value in (None, '') else [value]
            if value is None:
                if options.get('copyNil') is False: return _OMIT
                policy = str(rule.get('nullPolicy') or options.get('nullPolicy') or 'omit').lower()
                if policy == 'omit': return _OMIT
                if policy == 'empty-string': value = ''
                elif policy == 'default': value = rule.get('defaultValue', options.get('defaultValue'))
            if options.get('trimStrings') and isinstance(value, str): value = value.strip()
            target_type = rule.get('targetType') or ''
            if collection_item:
                target_type = target_type.removesuffix('[]')
            value = _coerce(value, target_type, str(options.get('typeCoercion') or 'safe').lower(), tick)
            if isinstance(value, (float, dict, list, tuple)):
                check_output_numbers(value)
            return value
        except Exception as error:
            return recover_field(error, rule, target)

    def map_field(rule, scope=_OMIT, scope_source='', target=None, *, collection_item=False):
        nonlocal sequence_paths
        # copy-of copies a node sequence, like a repeating rule's collection.
        sequence_paths = str(rule.get('operator', '')).lower() == 'copy-of'
        try:
            value, present = conditional_value(rule, scope, scope_source)
        except Exception as error:
            return recover_field(error, rule, target)
        finally:
            sequence_paths = False
        return mapped_value(rule, value, target=target, collection_item=collection_item) if present and value is not _OMIT else _OMIT

    def write_field(output, path, value, rule, target=None):
        if value is _OMIT: return
        if not collect_errors:
            set_path(output, path, value)
            return
        try:
            set_path(output, path, value)
        except ValueError as error:
            recover_field(error, rule, target, recoverable=False)

    def render_loop(loop: dict, scope: Any = _OMIT, scope_source: str = '', diagnostic_path=None) -> list[Any]:
        selection = loop.get('select') or loop.get('source')
        group_source = mapping_group_source(loop_contexts, (frame[5] for frame in loop_contexts))
        loop_source = mapping_collection_path(selection, scope_source, group_source=group_source, allow_bare=True,
                                              ancestors=tuple(frame[5] for frame in loop_contexts))
        nonlocal sequence_paths
        sequence_paths = True
        try:
            value = resolve_value(loop, scope, scope_source)
        except Exception as error:
            recover_field(error, loop, diagnostic_path, recoverable=False)
            return []
        finally:
            sequence_paths = False
        if value is _OMIT: return _OMIT
        values = value if isinstance(value, list) else ([] if value in (None, '') else [value])
        operator = str(loop.get('operator', '')).lower()
        if operator == 'copy-of':
            copied = []
            for index, item in enumerate(values, start=1):
                tick()
                target = f'{diagnostic_path}[{index}]' if collect_errors else None
                value = mapped_value(loop, item, collection_item=True, target=target)
                if value is not _OMIT: copied.append(_copy_value(value))
            return copied
        parent_ref = mapping_source_parent(loop_source) if not loop_contexts else None
        source_parent = resolve_value({'source': parent_ref}, scope, scope_source) if parent_ref else None
        iterations = ((item, None, _OMIT) for item in values)
        if operator == 'for-each-group':
            grouped = {}
            group_by = str(loop.get('groupBy') or '').strip()
            inherited_group, inherited_key = loop_contexts[-1][1:3] if loop_contexts else (None, _OMIT)
            for index, item in enumerate(values, start=1):
                if group_by:
                    loop_contexts.append((item, inherited_group, inherited_key, index, source_parent, loop_source, {}))
                    try:
                        key = resolve_value({'source': group_by}, item, loop_source, grouping_key=True)
                    except Exception as error:
                        recover_field(error, loop, f'{diagnostic_path}[{index}]', group_by, recoverable=False)
                        continue
                    finally:
                        loop_contexts.pop()
                else:
                    tick()
                    key = item
                grouped.setdefault(mapping_group_identity(key), (key, []))[1].append(item)
            iterations = [(items[0], items, key) for key, items in grouped.values()]

        target = str(loop['target']).strip('.')
        occurrence_id = loop.get('occurrenceId')
        if id(loop) not in loop_plans:
            descendants = [rule for rule in rules if under(str(rule['target']).strip('.'), target) and rule.get('occurrenceId') == occurrence_id]
            nested_loops = child_loops.get(id(loop), [])
            nested_targets = [str(candidate['target']).strip('.') for candidate in nested_loops if not candidate.get('duplicateOf')]
            direct = [rule for rule in descendants if id(rule) not in loop_ids and not any(under(str(rule['target']).strip('.'), nested) for nested in nested_targets)]
            loop_plans[id(loop)] = (descendants,
                [(nested, _relative_path(str(nested['target']), target)) for nested in nested_loops],
                [(child, _relative_path(str(child['target']), target)) for child in direct])
        descendants, nested_loops, direct = loop_plans[id(loop)]
        output: list[Any] = []
        item_expression = loop.get('itemExpression')
        if item_expression and (descendants or nested_loops):
            error = ValueError(f'{target}: clear Item value or remove the child mappings')
            if not collect_errors: raise error
            recover_field(error, loop, diagnostic_path, recoverable=False)
            return []
        child_free = not descendants and not nested_loops and not loop.get('mapChildren')
        item_type = str(loop.get('targetType') or '').lower()
        scalar_array = item_type.endswith('[]') and set(item_type[:-2].split('|')) <= {
            'string', 'boolean', 'bool', 'integer', 'int', 'long', 'short', 'byte', 'number', 'decimal', 'double', 'float',
        }
        def iteration_focus(iteration, position):
            item, group, key = iteration
            if group is None and loop_contexts:
                group, key = loop_contexts[-1][1:3]
            return item, group, key, position, source_parent, loop_source, {}

        def sort_key(expression, iteration, position):
            loop_contexts.append(iteration_focus(iteration, position))
            try:
                return resolve_value({'source': expression}, iteration[0], loop_source, grouping_key=True)
            finally:
                loop_contexts.pop()

        try:
            iterations = order_mapping_iterations(iterations, loop, sort_key)
            bindings = tuple(mapping_loop_bindings(loop))
        except Exception as error:
            recover_field(error, loop, diagnostic_path, recoverable=False)
            return []
        if options.get('inputMappingSemantics') and child_free and not item_expression and not bindings:
            if operator == 'for-each-group':
                return [{'key': str(key), 'items': _copy_value(group)} for _, group, key in iterations]
            return [_copy_value(item) for item, _, _ in iterations]
        for index, (current, current_group, key) in enumerate(iterations, start=1):
            tick()
            item_path = f'{diagnostic_path}[{index}]' if collect_errors else None
            if child_free and not item_expression and not bindings and (loop.get('duplicateOf') or operator == 'for-each' and scalar_array):
                item = mapped_value(loop, current, collection_item=True, target=item_path)
                if item is not _OMIT: output.append(_copy_value(item))
                continue
            frame = iteration_focus((current, current_group, key), index)
            loop_contexts.append(frame)
            current_group = frame[1]
            try:
                for name, expression in bindings:
                    frame[6][name] = resolve_value({'source': expression}, current, loop_source, text_around=True)
            except Exception as error:
                loop_contexts.pop()
                recover_field(error, loop, item_path, expression, recoverable=False)
                continue
            if child_free and not item_expression and (options.get('inputMappingSemantics') or loop.get('duplicateOf') or operator == 'for-each' and scalar_array):
                loop_contexts.pop()
                item = ({'key': str(key), 'items': current_group} if operator == 'for-each-group' and options.get('inputMappingSemantics')
                        else mapped_value(loop, current, collection_item=True, target=item_path))
                if item is not _OMIT: output.append(_copy_value(item))
                continue
            if item_expression:
                try:
                    item = map_field({**loop, 'select': None, 'source': item_expression}, current, loop_source,
                                     item_path, collection_item=True)
                finally:
                    loop_contexts.pop()
                if item is not _OMIT: output.append(_copy_value(item))
                continue
            item_result: dict[str, Any] = {}
            for child, relative_target in direct:
                if relative_target is None or not relative_target: continue
                child_path = f'{item_path}.{relative_target}' if collect_errors else None
                child_value = map_field(child, current, loop_source, child_path)
                write_field(item_result, relative_target, child_value, child, child_path)
            for nested, relative_target in nested_loops:
                if relative_target:
                    nested_scope = current_group if _clean_path(nested.get('source')) == 'current-group()' else current
                    nested_path = f'{item_path}.{relative_target}' if collect_errors else None
                    write_loop(item_result, relative_target, nested, nested_scope, loop_source, nested_path)
            loop_contexts.pop()
            try:
                item = transform_value(item_result, loop.get('functions', []), lookup_tables)
                if loop.get('functions'):
                    check_output_numbers(item)
            except Exception as error:
                item = recover_field(error, loop, item_path)
            if item is not _OMIT: output.append(item if item is item_result else _copy_value(item))
        return output

    def write_loop(output, target, loop, scope=_OMIT, scope_source='', diagnostic_path=None):
        path = diagnostic_path or target
        generated = render_loop(loop, scope, scope_source, path)
        if generated is _OMIT: return
        if not collect_errors:
            merge_loop(output, target, generated, loop)
            return
        try:
            merge_loop(output, target, generated, loop)
        except ValueError as error:
            recover_field(error, loop, path, recoverable=False)

    top_loops = child_loops.get(None, [])
    loop_targets = [str(loop['target']).strip('.') for loop in top_loops if not loop.get('duplicateOf')]
    for rule in rules:
        target = str(rule['target']).strip('.')
        if id(rule) in loop_ids or rule.get('occurrenceId') or any(under(target, loop_target) for loop_target in loop_targets): continue
        value = map_field(rule)
        write_field(result, target, value, rule)
    for loop in top_loops:
        target = str(loop['target'])
        write_loop(result, target, loop)
    tick()
    if unrecovered:
        failures = list(field_errors.values())
        if complete_report and diagnostics.validate and schema and not truncated:
            partial = _clean_empty(result) if options.get('removeEmptyStructures') else result
            try: failures += _errors_elsewhere(validate_output(partial, schema, tick, xsd_options=options), failed_targets)
            except Exception: pass  # noqa: BLE001, S110 - the failed rules are reported in any case
        raise MappingRuleFailures(failures[:error_limit], truncated or len(failures) > error_limit)
    if field_errors:
        diagnostics.update(mappingErrors=list(field_errors.values()), mappingErrorsTruncated=truncated)
    if options.get('removeEmptyStructures'): result = _clean_empty(result)
    if str(options.get('nativeXmlOutput') or '').strip().lower() in ('true', '1', 'yes', 'on'):
        from .data_formats import DataFormats, render_xsd_value, xsd_shape
        from .mapper_xml import element_value, parse_xml, xml_result_shape
        if not isinstance(schema, str) or not schema.lstrip().startswith('<'):
            raise ValueError('Rendering XML from visual mappings requires an XSD target schema')
        config = {'_formatSchemaPath': options.get('xmlTargetSchemaPath', ''),
                  '_formatSchemaAssets': (options.get('xmlSchemaDocuments') or {}).items()}
        bundle = DataFormats.schema_bundle(config, {}, schema)
        shape = xsd_shape(schema, bundle=bundle)
        name = shape['xml']['name']
        if set(result) != {name}:
            raise ValueError(f'Map the XML output under the selected XSD root {name}')
        try: xml = render_xsd_value(shape, result[name], default_namespace=True, nil_for_null=options.get('copyNil', True))
        except Exception as error:
            from .input_report import ValueErrors, report, xml_value_errors
            try:
                errors = xml_value_errors(name, result[name])[0] or [str(error)]
                errors += ['Schema: ' + text for text in validate_output(result, schema, tick, xsd_options=options) if text not in errors]
            except Exception: raise error from None  # noqa: BLE001
            if len(errors) < 2: raise
            raise report('The mapped output cannot be written as XML', errors, kind=ValueErrors,
                         fault_type=getattr(error, 'fault_type', None) or type(error).__name__) from error
        root = parse_xml(xml)
        shape = xml_result_shape(root, schema, options.get('xmlSchemaDocuments'),
                                 options.get('xmlTargetSchemaPath', ''), validate=options.get('validateOutput', True))
        tick()
        maximum_kb = int(options.get('maxOutputSizeKb') or 0)
        if maximum_kb and len(xml.encode('utf-8')) > maximum_kb * 1024:
            raise ValueError(f'Mapped output exceeds {maximum_kb} KB limit')
        output = {name: element_value(root, local_names=True, shape=shape),
                  'xmlString': xml, 'xml': xml, 'root': root.tag, 'value': element_value(root, shape=shape)}
        if options.get('includeStructuredDocument'):
            output['structuredDocument'] = result
        return output
    validation_errors = validate_output(result, schema, tick, xsd_options=options) if options.get('validateOutput', True) else []
    if validation_errors: raise _contract_failure(validation_errors)
    maximum_kb = int(options.get('maxOutputSizeKb') or 0)
    if maximum_kb:
        remaining = maximum_kb * 1024
        encoder = json.JSONEncoder(ensure_ascii=False, separators=(',', ':'), allow_nan=False, default=str)
        for chunk in encoder.iterencode(result):
            remaining -= len(chunk.encode('utf-8', 'backslashreplace'))
            if remaining < 0:
                raise ValueError(f'Mapped output exceeds {maximum_kb} KB limit')
        if (clock.monotonic() - started) * 1000 > maximum_ms:
            raise MappingExecutionLimit('Transformation execution deadline exceeded')
    return result
