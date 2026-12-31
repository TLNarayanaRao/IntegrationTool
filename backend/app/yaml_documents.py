"""Parse YAML text into data and render data as YAML.

Only the safe YAML subset is read and written: plain mappings, sequences and
scalars. Tags that construct Python objects are rejected, so a document from a
partner cannot run code or create arbitrary types.
"""
from __future__ import annotations

import base64
import datetime as _datetime
import json
import math
import re
import uuid
from decimal import Decimal

import yaml

from .faults import RuntimeFault
from .json_exact import exact_float
from .text_safety import decode_received

OPERATIONS = frozenset({'yaml_parse', 'yaml_render'})
MAX_YAML_BYTES = 20 * 1024 * 1024
MAX_ALIAS_ITEMS = 1_000_000


def _add_core_scalars(kind_of_class):
    for kind, pattern, first in (
            ('bool', r'true|True|TRUE|false|False|FALSE', 'tTfF'),
            ('int', r'[-+]?(?:0|[1-9][0-9]*)|0o[0-7]+|0x[0-9a-fA-F]+', '-+0123456789'),
            ('float', r'[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*(?:[eE][-+]?[0-9]+)?|[eE][-+]?[0-9]+))|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)',
             '-+0123456789.')):
        kind_of_class.add_implicit_resolver('tag:yaml.org,2002:' + kind, re.compile(f'(?:{pattern})$'), list(first))


def _exact_number(loader, node):
    """An amount with more digits than a float holds keeps them all, as in Parse JSON."""
    text = loader.construct_scalar(node).replace('_', '')
    return exact_float(text) if re.fullmatch(r'[-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?', text) else loader.construct_yaml_float(node)


def _core_scalars(loader):
    """Read plain scalars as YAML 1.2 does.

    The YAML 1.1 rules of the library change integration data without a word:
    the country code NO became false, the postcode 01234 the number 668 and
    the time 12:30 the number 750. Digits with a leading zero stay text."""
    replaced = {'tag:yaml.org,2002:' + kind for kind in ('bool', 'int', 'float')}
    loader.yaml_implicit_resolvers = {first: [entry for entry in entries if entry[0] not in replaced]
                                      for first, entries in loader.yaml_implicit_resolvers.items()}
    _add_core_scalars(loader)
    loader.add_constructor('tag:yaml.org,2002:float', _exact_number)
    return loader


@_core_scalars
class _PlainLoader(yaml.SafeLoader):
    pass


@_core_scalars
class _Loader(getattr(yaml, 'CSafeLoader', yaml.SafeLoader)):
    """The safe loader, in C where available, with a bound on merged (<<) keys."""

    def flatten_mapping(self, node):
        super().flatten_mapping(node)
        if len(node.value) > MAX_ALIAS_ITEMS:
            raise YamlFault('The YAML document repeats too much content through aliases', 'YAML_PARSE')


class YamlFault(RuntimeFault):
    def __init__(self, message, fault_type, details=None):
        super().__init__(message, fault_type=fault_type, details=details or {})


def _flag(value, default=False):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _text(cfg, payload):
    value = cfg.get('yamlText')
    if value in (None, ''):
        value = payload.get('text', payload.get('content')) if isinstance(payload, dict) else payload
    if isinstance(value, (bytes, bytearray)):
        value = decode_received(value)
    if not isinstance(value, str):
        raise YamlFault('Supply YAML text to parse', 'YAML_PARSE')
    if len(value.encode('utf-8', 'surrogatepass')) > MAX_YAML_BYTES:
        raise YamlFault('The YAML document is larger than 20 MB', 'YAML_PARSE')
    return value.lstrip('\ufeff')


def _plain(value, budget):
    """JSON-compatible data: dates become ISO text and binary becomes base64.

    An alias is written out where it is used. ``budget`` bounds the result, as
    a few hundred bytes of nested aliases can stand for billions of items."""
    if isinstance(value, (dict, list, tuple, set)):
        budget[0] -= len(value)
        if budget[0] < 0:
            raise YamlFault('The YAML document repeats too much content through aliases', 'YAML_PARSE')
        if isinstance(value, dict):
            return {str(key) if not isinstance(key, str) else key: _plain(item, budget) for key, item in value.items()}
        return [_plain(item, budget) for item in value]
    if isinstance(value, (_datetime.date, _datetime.datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    if isinstance(value, float) and not math.isfinite(value):  # NaN and infinity are not JSON
        return None
    return value


def _load(text, multi):
    try:
        return list(yaml.load_all(text, _Loader)) if multi else [yaml.load(text, _Loader)]
    except yaml.YAMLError:
        # The Python loader decides doubtful documents and words the error.
        return list(yaml.load_all(text, _PlainLoader)) if multi else [yaml.load(text, _PlainLoader)]


def parse(cfg, payload):
    text = _text(cfg, payload)
    multi = _flag(cfg.get('yamlMultiDocument'))
    try:
        documents = _load(text, multi)
        budget = [len(text) + MAX_ALIAS_ITEMS]
        documents = [_plain(item, budget) for item in documents]
    except RecursionError:
        raise YamlFault('The YAML document is nested too deeply or refers to itself', 'YAML_PARSE') from None
    except yaml.YAMLError as error:
        mark = getattr(error, 'problem_mark', None)
        where = f' at line {mark.line + 1}, column {mark.column + 1}' if mark is not None else ''
        problem = getattr(error, 'problem', None) or str(error).splitlines()[0]
        raise YamlFault(f'Invalid YAML{where}: {problem}', 'YAML_PARSE',
                        {'line': mark.line + 1, 'column': mark.column + 1} if mark is not None else {}) from None
    return {'data': documents if multi else documents[0], 'documentCount': len(documents)}


class _Dumper(yaml.SafeDumper):
    def represent_str(self, data):
        # Unquoted, a reader folds these line breaks of Unicode into a space.
        unusual = '\x85' in data or '\u2028' in data or '\u2029' in data
        return self.represent_scalar('tag:yaml.org,2002:str', data, style='"' if unusual else None)


_Dumper.add_representer(str, _Dumper.represent_str)


_add_core_scalars(_Dumper)  # besides the 1.1 rules: text that either version reads as a number is quoted

_Dumper.add_representer(Decimal, lambda dumper, value: dumper.represent_scalar(
    'tag:yaml.org,2002:float' if value.as_tuple().exponent < 0 else 'tag:yaml.org,2002:int', format(value, 'f')))
for _kind in (_datetime.time, uuid.UUID):  # database values without a YAML type
    _Dumper.add_representer(_kind, lambda dumper, value: dumper.represent_str(
        value.isoformat() if isinstance(value, _datetime.time) else str(value)))


def render(cfg, payload):
    data = cfg['yamlData'] if cfg.get('yamlData') not in (None, '') else payload
    if isinstance(data, str) and _flag(cfg.get('yamlDataIsJson')):
        try:
            data = json.loads(data)
        except ValueError as error:
            raise YamlFault(f'Data is not valid JSON: {error}', 'YAML_RENDER') from None
    try:
        indent = int(cfg.get('yamlIndent') or 2)
    except (TypeError, ValueError):
        raise YamlFault('Indent must be a whole number from 2 to 9', 'YAML_RENDER') from None
    if not 2 <= indent <= 9:
        raise YamlFault('Indent must be a whole number from 2 to 9', 'YAML_RENDER')
    multi = _flag(cfg.get('yamlMultiDocument'))
    if multi and not isinstance(data, list):
        raise YamlFault('Several documents are rendered from a list, one item per document', 'YAML_RENDER')
    options = dict(Dumper=_Dumper, sort_keys=_flag(cfg.get('yamlSortKeys')), indent=indent, allow_unicode=True,
                   default_flow_style=False, explicit_start=_flag(cfg.get('yamlExplicitStart')) or multi)
    try:
        text = yaml.dump_all(data, **options) if multi else yaml.dump(data, **options)
    except yaml.representer.RepresenterError as error:
        raise YamlFault(f'This value cannot be written as YAML: {error}', 'YAML_RENDER') from None
    return {'text': text, 'bytes': len(text.encode('utf-8'))}


def execute(operation, cfg, payload):
    if operation == 'yaml_parse':
        return parse(cfg, payload)
    if operation == 'yaml_render':
        return render(cfg, payload)
    raise YamlFault(f'Unknown YAML operation {operation!r}', 'YAML_CONFIG')
